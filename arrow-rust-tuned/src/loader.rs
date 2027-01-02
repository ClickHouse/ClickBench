use arrow::array::{
    Array, BinaryArray, BinaryViewArray, Int16Array, Int32Array, Int64Array, Int8Array,
    LargeBinaryArray, LargeStringArray, StringArray, StringViewArray, UInt16Array, UInt32Array,
    UInt64Array, UInt8Array,
};
use arrow::datatypes::DataType;
use arrow::record_batch::RecordBatch;
use parquet::arrow::arrow_reader::ParquetRecordBatchReaderBuilder;
use parquet::arrow::ProjectionMask;
use std::fs::File;
use std::path::Path;

pub struct StringCol {
    pub headers: Vec<u64>,
    pub offsets: Vec<u64>,
    pub data: Vec<u8>,
}

impl StringCol {
    pub fn with_capacity(rows: usize, bytes_est: usize) -> Self {
        let mut offsets = Vec::with_capacity(rows + 1);
        offsets.push(0);
        Self {
            headers: Vec::with_capacity(rows),
            offsets,
            data: Vec::with_capacity(bytes_est),
        }
    }

    #[inline(always)]
    pub fn push_bytes(&mut self, b: &[u8]) {
        let len = b.len() as u32;
        let mut p = [0u8; 4];
        let copy_n = b.len().min(4);
        p[..copy_n].copy_from_slice(&b[..copy_n]);
        let prefix = u32::from_be_bytes(p) as u64;
        self.headers.push((prefix << 32) | (len as u64));
        self.data.extend_from_slice(b);
        self.offsets.push(self.data.len() as u64);
    }

    #[inline(always)]
    pub fn get_bytes(&self, idx: usize) -> &[u8] {
        let start = self.offsets[idx] as usize;
        let end = self.offsets[idx + 1] as usize;
        &self.data[start..end]
    }

    #[inline(always)]
    pub fn get_str(&self, idx: usize) -> &str {
        unsafe { std::str::from_utf8_unchecked(self.get_bytes(idx)) }
    }

    #[inline(always)]
    pub fn is_empty_at(&self, idx: usize) -> bool {
        (self.headers[idx] as u32) == 0
    }

    #[inline(always)]
    pub fn len_at(&self, idx: usize) -> usize {
        (self.headers[idx] as u32) as usize
    }

    pub fn byte_size(&self) -> usize {
        self.headers.len() * 8 + self.offsets.len() * 8 + self.data.len()
    }
}
pub struct HitTable {
    pub file_bytes: usize,
    pub num_rows: usize,
    pub watch_id: Vec<i64>,
    pub user_id: Vec<i64>,
    pub client_ip: Vec<i32>,
    pub counter_id: Vec<u32>,
    pub region_id: Vec<u32>,
    pub event_time: Vec<i64>,
    pub event_date: Vec<i32>,
    pub resolution_width: Vec<u16>,
    pub window_client_width: Vec<u16>,
    pub window_client_height: Vec<u16>,
    pub adv_engine_id: Vec<u8>,
    pub search_engine_id: Vec<u8>,
    pub mobile_phone: Vec<u8>,
    pub is_refresh: Vec<u8>,
    pub dont_count_hits: Vec<u8>,
    pub is_link: Vec<u8>,
    pub is_download: Vec<u8>,
    pub trafic_source_id: Vec<i8>,
    pub referer_hash: Vec<i64>,
    pub url_hash: Vec<i64>,
    pub url: StringCol,
    pub title: StringCol,
    pub referer: StringCol,
    pub referer_domain: StringCol,
    pub search_phrase: StringCol,
    pub mobile_phone_model: StringCol,
}

impl HitTable {
    pub fn estimated_bytes(&self) -> usize {
        self.file_bytes + self.num_rows * (8 + 8 + 4 + 4 + 4 + 8 + 4 + 2 + 2 + 2 + 1 + 1 + 1 + 1 + 1 + 1 + 1 + 1 + 8 + 8)
            + self.url.byte_size()
            + self.title.byte_size()
            + self.referer.byte_size()
            + self.referer_domain.byte_size()
            + self.search_phrase.byte_size()
            + self.mobile_phone_model.byte_size()
    }
}

#[inline]
fn extract_domain(referer: &[u8]) -> &[u8] {
    let rest = if let Some(r) = referer.strip_prefix(b"http://") {
        r
    } else if let Some(r) = referer.strip_prefix(b"https://") {
        r
    } else {
        return referer;
    };
    let slash_pos = match memchr::memchr(b'/', rest) {
        Some(pos) => pos,
        None => return referer,
    };
    let host = &rest[..slash_pos];
    if host.is_empty() {
        return referer;
    }
    host.strip_prefix(b"www.").unwrap_or(host)
}
fn read_i64_col(batch: &RecordBatch, idx: usize, out: &mut Vec<i64>) {
    let col = batch.column(idx);
    match col.data_type() {
        DataType::Int64 => out.extend_from_slice(col.as_any().downcast_ref::<Int64Array>().unwrap().values()),
        DataType::UInt64 => out.extend(col.as_any().downcast_ref::<UInt64Array>().unwrap().values().iter().map(|&v| v as i64)),
        DataType::Int32 => out.extend(col.as_any().downcast_ref::<Int32Array>().unwrap().values().iter().map(|&v| v as i64)),
        DataType::UInt32 => out.extend(col.as_any().downcast_ref::<UInt32Array>().unwrap().values().iter().map(|&v| v as i64)),
        _ => panic!("Unsupported i64 column type: {:?}", col.data_type()),
    }
}

fn read_i32_col(batch: &RecordBatch, idx: usize, out: &mut Vec<i32>) {
    let col = batch.column(idx);
    match col.data_type() {
        DataType::Int32 | DataType::Date32 => out.extend_from_slice(
            col.as_any()
                .downcast_ref::<Int32Array>()
                .map(|a| a.values().as_ref())
                .unwrap_or_else(|| {
                    col.as_any()
                        .downcast_ref::<arrow::array::Date32Array>()
                        .unwrap()
                        .values()
                        .as_ref()
                }),
        ),
        DataType::Int64 => out.extend(col.as_any().downcast_ref::<Int64Array>().unwrap().values().iter().map(|&v| v as i32)),
        DataType::UInt16 => out.extend(col.as_any().downcast_ref::<UInt16Array>().unwrap().values().iter().map(|&v| v as i32)),
        DataType::UInt32 => out.extend(col.as_any().downcast_ref::<UInt32Array>().unwrap().values().iter().map(|&v| v as i32)),
        DataType::Int16 => out.extend(col.as_any().downcast_ref::<Int16Array>().unwrap().values().iter().map(|&v| v as i32)),
        _ => panic!("Unsupported i32 column type: {:?}", col.data_type()),
    }
}

fn read_u32_col(batch: &RecordBatch, idx: usize, out: &mut Vec<u32>) {
    let col = batch.column(idx);
    match col.data_type() {
        DataType::UInt32 => out.extend_from_slice(col.as_any().downcast_ref::<UInt32Array>().unwrap().values()),
        DataType::Int32 => out.extend(col.as_any().downcast_ref::<Int32Array>().unwrap().values().iter().map(|&v| v as u32)),
        DataType::Int64 => out.extend(col.as_any().downcast_ref::<Int64Array>().unwrap().values().iter().map(|&v| v as u32)),
        DataType::UInt16 => out.extend(col.as_any().downcast_ref::<UInt16Array>().unwrap().values().iter().map(|&v| v as u32)),
        DataType::Int16 => out.extend(col.as_any().downcast_ref::<Int16Array>().unwrap().values().iter().map(|&v| v as u32)),
        _ => panic!("Unsupported u32 column type: {:?}", col.data_type()),
    }
}

fn read_u16_col(batch: &RecordBatch, idx: usize, out: &mut Vec<u16>) {
    let col = batch.column(idx);
    match col.data_type() {
        DataType::UInt16 => out.extend_from_slice(col.as_any().downcast_ref::<UInt16Array>().unwrap().values()),
        DataType::Int16 => out.extend(col.as_any().downcast_ref::<Int16Array>().unwrap().values().iter().map(|&v| v as u16)),
        DataType::Int32 => out.extend(col.as_any().downcast_ref::<Int32Array>().unwrap().values().iter().map(|&v| v as u16)),
        DataType::Int64 => out.extend(col.as_any().downcast_ref::<Int64Array>().unwrap().values().iter().map(|&v| v as u16)),
        _ => panic!("Unsupported u16 column type: {:?}", col.data_type()),
    }
}

fn read_u8_col(batch: &RecordBatch, idx: usize, out: &mut Vec<u8>) {
    let col = batch.column(idx);
    match col.data_type() {
        DataType::UInt8 => out.extend_from_slice(col.as_any().downcast_ref::<UInt8Array>().unwrap().values()),
        DataType::Int8 => out.extend(col.as_any().downcast_ref::<Int8Array>().unwrap().values().iter().map(|&v| v as u8)),
        DataType::Int16 => out.extend(col.as_any().downcast_ref::<Int16Array>().unwrap().values().iter().map(|&v| v as u8)),
        DataType::Int32 => out.extend(col.as_any().downcast_ref::<Int32Array>().unwrap().values().iter().map(|&v| v as u8)),
        DataType::Int64 => out.extend(col.as_any().downcast_ref::<Int64Array>().unwrap().values().iter().map(|&v| v as u8)),
        _ => panic!("Unsupported u8 column type: {:?}", col.data_type()),
    }
}

fn read_i8_col(batch: &RecordBatch, idx: usize, out: &mut Vec<i8>) {
    let col = batch.column(idx);
    match col.data_type() {
        DataType::Int8 => out.extend_from_slice(col.as_any().downcast_ref::<Int8Array>().unwrap().values()),
        DataType::Int16 => out.extend(col.as_any().downcast_ref::<Int16Array>().unwrap().values().iter().map(|&v| v as i8)),
        DataType::Int32 => out.extend(col.as_any().downcast_ref::<Int32Array>().unwrap().values().iter().map(|&v| v as i8)),
        DataType::Int64 => out.extend(col.as_any().downcast_ref::<Int64Array>().unwrap().values().iter().map(|&v| v as i8)),
        _ => panic!("Unsupported i8 column type: {:?}", col.data_type()),
    }
}
fn read_str_col(batch: &RecordBatch, idx: usize, out: &mut StringCol, domain_out: Option<&mut StringCol>) {
    let col = batch.column(idx);
    let mut dom = domain_out;
    let mut push = |b: &[u8]| {
        out.push_bytes(b);
        if let Some(ref mut d) = dom {
            d.push_bytes(extract_domain(b));
        }
    };
    match col.data_type() {
        DataType::Utf8 => {
            let arr = col.as_any().downcast_ref::<StringArray>().unwrap();
            for i in 0..arr.len() {
                push(if arr.is_null(i) { b"" } else { arr.value(i).as_bytes() });
            }
        }
        DataType::LargeUtf8 => {
            let arr = col.as_any().downcast_ref::<LargeStringArray>().unwrap();
            for i in 0..arr.len() {
                push(if arr.is_null(i) { b"" } else { arr.value(i).as_bytes() });
            }
        }
        DataType::Utf8View => {
            let arr = col.as_any().downcast_ref::<StringViewArray>().unwrap();
            for i in 0..arr.len() {
                push(if arr.is_null(i) { b"" } else { arr.value(i).as_bytes() });
            }
        }
        DataType::Binary => {
            let arr = col.as_any().downcast_ref::<BinaryArray>().unwrap();
            for i in 0..arr.len() {
                push(if arr.is_null(i) { b"" } else { arr.value(i) });
            }
        }
        DataType::LargeBinary => {
            let arr = col.as_any().downcast_ref::<LargeBinaryArray>().unwrap();
            for i in 0..arr.len() {
                push(if arr.is_null(i) { b"" } else { arr.value(i) });
            }
        }
        DataType::BinaryView => {
            let arr = col.as_any().downcast_ref::<BinaryViewArray>().unwrap();
            for i in 0..arr.len() {
                push(if arr.is_null(i) { b"" } else { arr.value(i) });
            }
        }
        _ => panic!("Unsupported string column type: {:?}", col.data_type()),
    }
}

pub fn load_hits(path: &Path) -> Result<HitTable, Box<dyn std::error::Error + Send + Sync>> {
    let file_bytes = std::fs::metadata(path)?.len() as usize;
    let file = File::open(path)?;
    let builder = ParquetRecordBatchReaderBuilder::try_new(file)?;
    let total_rows = builder.metadata().file_metadata().num_rows() as usize;
    let schema = builder.schema().clone();

    let needed = [
        "WatchID", "UserID", "ClientIP", "CounterID", "RegionID", "EventTime", "EventDate",
        "ResolutionWidth", "WindowClientWidth", "WindowClientHeight", "AdvEngineID",
        "SearchEngineID", "MobilePhone", "IsRefresh", "DontCountHits", "IsLink", "IsDownload",
        "TraficSourceID", "RefererHash", "URLHash", "URL", "Title", "Referer", "SearchPhrase",
        "MobilePhoneModel",
    ];
    let mut indices = Vec::with_capacity(needed.len());
    for name in &needed {
        indices.push(schema.index_of(name)?);
    }
    let mask = ProjectionMask::roots(builder.parquet_schema(), indices);
    let reader = builder.with_projection(mask).with_batch_size(262_144).build()?;

    let mut table = HitTable {
        file_bytes,
        num_rows: 0,
        watch_id: Vec::with_capacity(total_rows),
        user_id: Vec::with_capacity(total_rows),
        client_ip: Vec::with_capacity(total_rows),
        counter_id: Vec::with_capacity(total_rows),
        region_id: Vec::with_capacity(total_rows),
        event_time: Vec::with_capacity(total_rows),
        event_date: Vec::with_capacity(total_rows),
        resolution_width: Vec::with_capacity(total_rows),
        window_client_width: Vec::with_capacity(total_rows),
        window_client_height: Vec::with_capacity(total_rows),
        adv_engine_id: Vec::with_capacity(total_rows),
        search_engine_id: Vec::with_capacity(total_rows),
        mobile_phone: Vec::with_capacity(total_rows),
        is_refresh: Vec::with_capacity(total_rows),
        dont_count_hits: Vec::with_capacity(total_rows),
        is_link: Vec::with_capacity(total_rows),
        is_download: Vec::with_capacity(total_rows),
        trafic_source_id: Vec::with_capacity(total_rows),
        referer_hash: Vec::with_capacity(total_rows),
        url_hash: Vec::with_capacity(total_rows),
        url: StringCol::with_capacity(total_rows, total_rows * 48),
        title: StringCol::with_capacity(total_rows, total_rows * 32),
        referer: StringCol::with_capacity(total_rows, total_rows * 32),
        referer_domain: StringCol::with_capacity(total_rows, total_rows * 16),
        search_phrase: StringCol::with_capacity(total_rows, total_rows * 8),
        mobile_phone_model: StringCol::with_capacity(total_rows, total_rows * 4),
    };

    for batch_res in reader {
        let batch = batch_res?;
        let s = batch.schema();
        read_i64_col(&batch, s.index_of("WatchID")?, &mut table.watch_id);
        read_i64_col(&batch, s.index_of("UserID")?, &mut table.user_id);
        read_i32_col(&batch, s.index_of("ClientIP")?, &mut table.client_ip);
        read_u32_col(&batch, s.index_of("CounterID")?, &mut table.counter_id);
        read_u32_col(&batch, s.index_of("RegionID")?, &mut table.region_id);
        read_i64_col(&batch, s.index_of("EventTime")?, &mut table.event_time);
        read_i32_col(&batch, s.index_of("EventDate")?, &mut table.event_date);
        read_u16_col(&batch, s.index_of("ResolutionWidth")?, &mut table.resolution_width);
        read_u16_col(&batch, s.index_of("WindowClientWidth")?, &mut table.window_client_width);
        read_u16_col(&batch, s.index_of("WindowClientHeight")?, &mut table.window_client_height);
        read_u8_col(&batch, s.index_of("AdvEngineID")?, &mut table.adv_engine_id);
        read_u8_col(&batch, s.index_of("SearchEngineID")?, &mut table.search_engine_id);
        read_u8_col(&batch, s.index_of("MobilePhone")?, &mut table.mobile_phone);
        read_u8_col(&batch, s.index_of("IsRefresh")?, &mut table.is_refresh);
        read_u8_col(&batch, s.index_of("DontCountHits")?, &mut table.dont_count_hits);
        read_u8_col(&batch, s.index_of("IsLink")?, &mut table.is_link);
        read_u8_col(&batch, s.index_of("IsDownload")?, &mut table.is_download);
        read_i8_col(&batch, s.index_of("TraficSourceID")?, &mut table.trafic_source_id);
        read_i64_col(&batch, s.index_of("RefererHash")?, &mut table.referer_hash);
        read_i64_col(&batch, s.index_of("URLHash")?, &mut table.url_hash);
        read_str_col(&batch, s.index_of("URL")?, &mut table.url, None);
        read_str_col(&batch, s.index_of("Title")?, &mut table.title, None);
        read_str_col(&batch, s.index_of("Referer")?, &mut table.referer, Some(&mut table.referer_domain));
        read_str_col(&batch, s.index_of("SearchPhrase")?, &mut table.search_phrase, None);
        read_str_col(&batch, s.index_of("MobilePhoneModel")?, &mut table.mobile_phone_model, None);
        table.num_rows += batch.num_rows();
    }

    Ok(table)
}

pub fn read_full_rows_by_indices(path: &Path, target_rows: &[usize]) -> Result<String, String> {
    use arrow::util::display::array_value_to_string;
    let file = File::open(path).map_err(|e| e.to_string())?;
    let builder = ParquetRecordBatchReaderBuilder::try_new(file).map_err(|e| e.to_string())?;
    let schema = builder.schema().clone();
    let headers: Vec<String> = schema.fields().iter().map(|f| f.name().clone()).collect();
    let reader = builder.with_batch_size(262_144).build().map_err(|e| e.to_string())?;

    let mut found: Vec<(usize, Vec<String>)> = Vec::with_capacity(target_rows.len());
    let mut row_offset = 0usize;
    for batch_res in reader {
        let batch = batch_res.map_err(|e| e.to_string())?;
        let b_len = batch.num_rows();
        let b_end = row_offset + b_len;
        for (rank, &tr) in target_rows.iter().enumerate() {
            if tr >= row_offset && tr < b_end {
                let local_r = tr - row_offset;
                let mut vals = Vec::with_capacity(batch.num_columns());
                for c in 0..batch.num_columns() {
                    let s = array_value_to_string(batch.column(c), local_r).unwrap_or_default();
                    vals.push(s);
                }
                found.push((rank, vals));
            }
        }
        row_offset = b_end;
        if found.len() == target_rows.len() {
            break;
        }
    }
    found.sort_by_key(|p| p.0);
    let mut out = headers.join("\t");
    out.push('\n');
    for (_, vals) in found {
        out.push_str(&vals.join("\t"));
        out.push('\n');
    }
    Ok(out)
}
