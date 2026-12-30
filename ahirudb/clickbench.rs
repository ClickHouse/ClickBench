use ahiru_core::exec::IoRequest;
use ahiru_core::{FormatKind, Prepared, QueryStep, Session};
use std::fs::File;
use std::os::unix::fs::FileExt;

// Use the upstream shell's CSV renderer.
#[allow(dead_code)]
#[path = "../output.rs"]
mod output;
#[path = "../render.rs"]
mod render;

type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;

fn provide(session: &mut Session, file: &File, requests: Vec<IoRequest>) -> Result<()> {
    for request in requests {
        let mut data = vec![0; request.len.try_into()?];
        file.read_exact_at(&mut data, request.offset)?;
        session.provide(request.table, request.part, request.offset, data)?;
    }
    Ok(())
}

fn main() -> Result<()> {
    let mut args = std::env::args().skip(1);
    let sql = args.next().ok_or("missing SQL")?;
    let mut session = Session::new();
    let file = File::open(args.next().ok_or("missing Parquet path")?)?;
    session.register_remote_as("hits", file.metadata()?.len(), FormatKind::Parquet)?;
    let mut query = loop {
        match session.prepare(&sql, &[])? {
            Prepared::Ready(query) => break query,
            Prepared::NeedIo(requests) => provide(&mut session, &file, requests)?,
        }
    };
    let settings = output::Settings {
        mode: output::Mode::Csv,
        header: false,
        separator: ",".into(),
        ..Default::default()
    };
    let mut stdout = std::io::stdout().lock();
    let mut writer = output::Writer::new(&mut stdout, settings);
    writer.begin(&query.schema)?;
    loop {
        match session.step(&mut query)? {
            QueryStep::NeedIo(requests) => provide(&mut session, &file, requests)?,
            QueryStep::NeedCodec(_) => return Err("unsupported Parquet codec".into()),
            QueryStep::Batch(mut batch) => {
                batch.materialize();
                for row in 0..batch.num_rows() {
                    let values: Vec<_> = batch.cols.iter().map(|col| col.value_at(row)).collect();
                    writer.row(&values)?;
                }
            }
            QueryStep::Done => break,
        }
    }
    writer.finish()?;
    Ok(())
}
