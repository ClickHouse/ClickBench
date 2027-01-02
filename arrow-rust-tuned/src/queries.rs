use crate::loader::{HitTable, StringCol};
use ahash::RandomState;
use hashbrown::{HashMap, HashSet};
use memchr::memmem::Finder;
use rayon::prelude::*;
use std::cmp::Reverse;

const CHUNK_SIZE: usize = 262_144;

#[inline]
fn chunks_for(n: usize) -> std::ops::Range<usize> {
    0..n.div_ceil(CHUNK_SIZE)
}

#[inline]
fn chunk_bounds(chunk_idx: usize, n: usize) -> (usize, usize) {
    let start = chunk_idx * CHUNK_SIZE;
    let end = (start + CHUNK_SIZE).min(n);
    (start, end)
}

#[derive(Clone, Copy, Eq)]
struct FastStr<'a>(&'a [u8]);

impl<'a> PartialEq for FastStr<'a> {
    #[inline(always)]
    fn eq(&self, other: &Self) -> bool {
        self.0 == other.0
    }
}

impl<'a> std::hash::Hash for FastStr<'a> {
    #[inline(always)]
    fn hash<H: std::hash::Hasher>(&self, state: &mut H) {
        state.write(self.0);
    }
}

#[inline(always)]
fn fstr<'a>(col: &'a StringCol, idx: usize) -> FastStr<'a> {
    FastStr(col.get_bytes(idx))
}

fn format_rows(headers: &[&str], rows: &[Vec<String>]) -> String {
    let mut out = String::new();
    out.push_str(&headers.join("\t"));
    out.push('\n');
    for r in rows {
        out.push_str(&r.join("\t"));
        out.push('\n');
    }
    out
}
pub fn run_query(q_id: usize, t: &HitTable) -> Result<String, String> {
    let n = t.num_rows;
    match q_id {
        1 => Ok(n.to_string()),
        2 => {
            let cnt: usize = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    t.adv_engine_id[s..e].iter().filter(|&&v| v != 0).count()
                })
                .sum();
            Ok(cnt.to_string())
        }
        3 => {
            let (sum_adv, sum_res): (u64, u64) = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let sa: u64 = t.adv_engine_id[s..e].iter().map(|&v| v as u64).sum();
                    let sr: u64 = t.resolution_width[s..e].iter().map(|&v| v as u64).sum();
                    (sa, sr)
                })
                .reduce(|| (0, 0), |a, b| (a.0 + b.0, a.1 + b.1));
            Ok(format!("({}, {}, {:.6})", sum_adv, n, sum_res as f64 / n as f64))
        }
        4 => {
            let sum: i128 = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    t.user_id[s..e].iter().map(|&v| v as i128).sum::<i128>()
                })
                .sum();
            Ok(format!("{:.6}", sum as f64 / n as f64))
        }
        5 => {
            let sets: Vec<HashSet<i64, RandomState>> = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let mut set = HashSet::with_hasher(RandomState::new());
                    for &uid in &t.user_id[s..e] {
                        set.insert(uid);
                    }
                    set
                })
                .collect();
            let mut merged = HashSet::with_capacity_and_hasher(20_000_000, RandomState::new());
            for set in sets {
                merged.extend(set);
            }
            Ok(merged.len().to_string())
        }
        6 => {
            let sets: Vec<HashSet<FastStr<'_>, RandomState>> = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let mut set = HashSet::with_hasher(RandomState::new());
                    for i in s..e {
                        set.insert(fstr(&t.search_phrase, i));
                    }
                    set
                })
                .collect();
            let mut merged = HashSet::with_capacity_and_hasher(5_000_000, RandomState::new());
            for set in sets {
                merged.extend(set);
            }
            Ok(merged.len().to_string())
        }
        7 => {
            let (dmin, dmax) = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let mut mn = i32::MAX;
                    let mut mx = i32::MIN;
                    for &d in &t.event_date[s..e] {
                        if d < mn { mn = d; }
                        if d > mx { mx = d; }
                    }
                    (mn, mx)
                })
                .reduce(|| (i32::MAX, i32::MIN), |a, b| (a.0.min(b.0), a.1.max(b.1)));
            let min_str = chrono::NaiveDate::from_num_days_from_ce_opt(dmin + 719_163).unwrap();
            let max_str = chrono::NaiveDate::from_num_days_from_ce_opt(dmax + 719_163).unwrap();
            Ok(format!("({}, {})", min_str, max_str))
        }
        8 => {
            let counts = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let mut arr = [0u64; 256];
                    for &v in &t.adv_engine_id[s..e] {
                        arr[v as usize] += 1;
                    }
                    arr
                })
                .reduce(|| [0u64; 256], |mut a, b| {
                    for i in 1..256 { a[i] += b[i]; }
                    a
                });
            let mut pairs: Vec<(u8, u64)> = (1u8..=255)
                .filter_map(|i| if counts[i as usize] > 0 { Some((i, counts[i as usize])) } else { None })
                .collect();
            pairs.sort_by_key(|p| Reverse(p.1));
            let rows: Vec<Vec<String>> = pairs.into_iter().map(|(k, v)| vec![k.to_string(), v.to_string()]).collect();
            Ok(format_rows(&["AdvEngineID", "count"], &rows))
        }
        9 => {
            let mut global: HashMap<u32, HashSet<i64, RandomState>, RandomState> =
                HashMap::with_capacity_and_hasher(16_384, RandomState::new());
            let locals: Vec<HashMap<u32, HashSet<i64, RandomState>, RandomState>> = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let mut map: HashMap<u32, HashSet<i64, RandomState>, RandomState> =
                        HashMap::with_hasher(RandomState::new());
                    for i in s..e {
                        map.entry(t.region_id[i])
                            .or_insert_with(|| HashSet::with_hasher(RandomState::new()))
                            .insert(t.user_id[i]);
                    }
                    map
                })
                .collect();
            for m in locals {
                for (k, set) in m {
                    global.entry(k).or_insert_with(|| HashSet::with_hasher(RandomState::new())).extend(set);
                }
            }
            let mut res: Vec<(u32, usize)> = global.into_iter().map(|(k, s)| (k, s.len())).collect();
            res.sort_by_key(|p| Reverse(p.1));
            res.truncate(10);
            let rows: Vec<Vec<String>> = res.into_iter().map(|(k, v)| vec![k.to_string(), v.to_string()]).collect();
            Ok(format_rows(&["RegionID", "u"], &rows))
        }
        10 => {
            #[derive(Default)]
            struct Acc { adv_sum: u64, cnt: u64, res_sum: u64, users: HashSet<i64, RandomState> }
            let locals: Vec<HashMap<u32, Acc, RandomState>> = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let mut map: HashMap<u32, Acc, RandomState> = HashMap::with_hasher(RandomState::new());
                    for i in s..e {
                        let entry = map.entry(t.region_id[i]).or_insert_with(|| Acc {
                            users: HashSet::with_hasher(RandomState::new()),
                            ..Default::default()
                        });
                        entry.adv_sum += t.adv_engine_id[i] as u64;
                        entry.cnt += 1;
                        entry.res_sum += t.resolution_width[i] as u64;
                        entry.users.insert(t.user_id[i]);
                    }
                    map
                })
                .collect();
            let mut global: HashMap<u32, Acc, RandomState> = HashMap::with_capacity_and_hasher(16_384, RandomState::new());
            for m in locals {
                for (k, v) in m {
                    let e = global.entry(k).or_insert_with(|| Acc {
                        users: HashSet::with_hasher(RandomState::new()),
                        ..Default::default()
                    });
                    e.adv_sum += v.adv_sum;
                    e.cnt += v.cnt;
                    e.res_sum += v.res_sum;
                    e.users.extend(v.users);
                }
            }
            let mut res: Vec<(u32, Acc)> = global.into_iter().collect();
            res.sort_by_key(|p| Reverse(p.1.cnt));
            res.truncate(10);
            let rows: Vec<Vec<String>> = res
                .into_iter()
                .map(|(k, a)| {
                    vec![
                        k.to_string(),
                        a.adv_sum.to_string(),
                        a.cnt.to_string(),
                        format!("{:.6}", a.res_sum as f64 / a.cnt as f64),
                        a.users.len().to_string(),
                    ]
                })
                .collect();
            Ok(format_rows(
                &["RegionID", "AdvEngineID_sum", "count", "ResolutionWidth_mean", "UserID_nunique"],
                &rows,
            ))
        }
        11 => {
            let locals: Vec<HashMap<FastStr<'_>, HashSet<i64, RandomState>, RandomState>> = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let mut map: HashMap<FastStr<'_>, HashSet<i64, RandomState>, RandomState> =
                        HashMap::with_hasher(RandomState::new());
                    for i in s..e {
                        if !t.mobile_phone_model.is_empty_at(i) {
                            map.entry(fstr(&t.mobile_phone_model, i))
                                .or_insert_with(|| HashSet::with_hasher(RandomState::new()))
                                .insert(t.user_id[i]);
                        }
                    }
                    map
                })
                .collect();
            let mut global: HashMap<FastStr<'_>, HashSet<i64, RandomState>, RandomState> =
                HashMap::with_hasher(RandomState::new());
            for m in locals {
                for (k, set) in m {
                    global.entry(k).or_insert_with(|| HashSet::with_hasher(RandomState::new())).extend(set);
                }
            }
            let mut res: Vec<(&str, usize)> = global
                .into_iter()
                .map(|(k, s)| (unsafe { std::str::from_utf8_unchecked(k.0) }, s.len()))
                .collect();
            res.sort_by_key(|p| Reverse(p.1));
            res.truncate(10);
            let rows: Vec<Vec<String>> = res.into_iter().map(|(k, v)| vec![k.to_string(), v.to_string()]).collect();
            Ok(format_rows(&["MobilePhoneModel", "UserID"], &rows))
        }
        12 => {
            let locals: Vec<HashMap<(u8, FastStr<'_>), HashSet<i64, RandomState>, RandomState>> = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let mut map: HashMap<(u8, FastStr<'_>), HashSet<i64, RandomState>, RandomState> =
                        HashMap::with_hasher(RandomState::new());
                    for i in s..e {
                        if !t.mobile_phone_model.is_empty_at(i) {
                            map.entry((t.mobile_phone[i], fstr(&t.mobile_phone_model, i)))
                                .or_insert_with(|| HashSet::with_hasher(RandomState::new()))
                                .insert(t.user_id[i]);
                        }
                    }
                    map
                })
                .collect();
            let mut global: HashMap<(u8, FastStr<'_>), HashSet<i64, RandomState>, RandomState> =
                HashMap::with_hasher(RandomState::new());
            for m in locals {
                for (k, set) in m {
                    global.entry(k).or_insert_with(|| HashSet::with_hasher(RandomState::new())).extend(set);
                }
            }
            let mut res: Vec<(u8, &str, usize)> = global
                .into_iter()
                .map(|((mp, mpm), s)| (mp, unsafe { std::str::from_utf8_unchecked(mpm.0) }, s.len()))
                .collect();
            res.sort_by_key(|p| Reverse(p.2));
            res.truncate(10);
            let rows: Vec<Vec<String>> = res
                .into_iter()
                .map(|(mp, mpm, v)| vec![mp.to_string(), mpm.to_string(), v.to_string()])
                .collect();
            Ok(format_rows(&["MobilePhone", "MobilePhoneModel", "UserID"], &rows))
        }
        13 => {
            let locals: Vec<HashMap<FastStr<'_>, u64, RandomState>> = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let mut map: HashMap<FastStr<'_>, u64, RandomState> = HashMap::with_hasher(RandomState::new());
                    for i in s..e {
                        if !t.search_phrase.is_empty_at(i) {
                            *map.entry(fstr(&t.search_phrase, i)).or_insert(0) += 1;
                        }
                    }
                    map
                })
                .collect();
            let mut global: HashMap<FastStr<'_>, u64, RandomState> = HashMap::with_hasher(RandomState::new());
            for m in locals {
                for (k, v) in m {
                    *global.entry(k).or_insert(0) += v;
                }
            }
            let mut res: Vec<(&str, u64)> = global
                .into_iter()
                .map(|(k, v)| (unsafe { std::str::from_utf8_unchecked(k.0) }, v))
                .collect();
            res.sort_by_key(|p| Reverse(p.1));
            res.truncate(10);
            let rows: Vec<Vec<String>> = res.into_iter().map(|(k, v)| vec![k.to_string(), v.to_string()]).collect();
            Ok(format_rows(&["SearchPhrase", "count"], &rows))
        }
        14 => {
            let locals: Vec<HashMap<FastStr<'_>, HashSet<i64, RandomState>, RandomState>> = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let mut map: HashMap<FastStr<'_>, HashSet<i64, RandomState>, RandomState> =
                        HashMap::with_hasher(RandomState::new());
                    for i in s..e {
                        if !t.search_phrase.is_empty_at(i) {
                            map.entry(fstr(&t.search_phrase, i))
                                .or_insert_with(|| HashSet::with_hasher(RandomState::new()))
                                .insert(t.user_id[i]);
                        }
                    }
                    map
                })
                .collect();
            let mut global: HashMap<FastStr<'_>, HashSet<i64, RandomState>, RandomState> =
                HashMap::with_hasher(RandomState::new());
            for m in locals {
                for (k, set) in m {
                    global.entry(k).or_insert_with(|| HashSet::with_hasher(RandomState::new())).extend(set);
                }
            }
            let mut res: Vec<(&str, usize)> = global
                .into_iter()
                .map(|(k, s)| (unsafe { std::str::from_utf8_unchecked(k.0) }, s.len()))
                .collect();
            res.sort_by_key(|p| Reverse(p.1));
            res.truncate(10);
            let rows: Vec<Vec<String>> = res.into_iter().map(|(k, v)| vec![k.to_string(), v.to_string()]).collect();
            Ok(format_rows(&["SearchPhrase", "UserID"], &rows))
        }
        15 => {
            let locals: Vec<HashMap<(u8, FastStr<'_>), u64, RandomState>> = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let mut map: HashMap<(u8, FastStr<'_>), u64, RandomState> = HashMap::with_hasher(RandomState::new());
                    for i in s..e {
                        if !t.search_phrase.is_empty_at(i) {
                            *map.entry((t.search_engine_id[i], fstr(&t.search_phrase, i))).or_insert(0) += 1;
                        }
                    }
                    map
                })
                .collect();
            let mut global: HashMap<(u8, FastStr<'_>), u64, RandomState> = HashMap::with_hasher(RandomState::new());
            for m in locals {
                for (k, v) in m {
                    *global.entry(k).or_insert(0) += v;
                }
            }
            let mut res: Vec<(u8, &str, u64)> = global
                .into_iter()
                .map(|((se, sp), v)| (se, unsafe { std::str::from_utf8_unchecked(sp.0) }, v))
                .collect();
            res.sort_by_key(|p| Reverse(p.2));
            res.truncate(10);
            let rows: Vec<Vec<String>> = res
                .into_iter()
                .map(|(se, sp, v)| vec![se.to_string(), sp.to_string(), v.to_string()])
                .collect();
            Ok(format_rows(&["SearchEngineID", "SearchPhrase", "count"], &rows))
        }
        16 => {
            let locals: Vec<HashMap<i64, u64, RandomState>> = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let mut map: HashMap<i64, u64, RandomState> = HashMap::with_hasher(RandomState::new());
                    for &uid in &t.user_id[s..e] {
                        *map.entry(uid).or_insert(0) += 1;
                    }
                    map
                })
                .collect();
            let mut global: HashMap<i64, u64, RandomState> = HashMap::with_capacity_and_hasher(20_000_000, RandomState::new());
            for m in locals {
                for (k, v) in m {
                    *global.entry(k).or_insert(0) += v;
                }
            }
            let mut res: Vec<(i64, u64)> = global.into_iter().collect();
            res.sort_by_key(|p| Reverse(p.1));
            res.truncate(10);
            let rows: Vec<Vec<String>> = res.into_iter().map(|(k, v)| vec![k.to_string(), v.to_string()]).collect();
            Ok(format_rows(&["UserID", "count"], &rows))
        }
        17 => {
            let locals: Vec<HashMap<(i64, FastStr<'_>), u64, RandomState>> = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let mut map: HashMap<(i64, FastStr<'_>), u64, RandomState> = HashMap::with_hasher(RandomState::new());
                    for i in s..e {
                        *map.entry((t.user_id[i], fstr(&t.search_phrase, i))).or_insert(0) += 1;
                    }
                    map
                })
                .collect();
            let mut global: HashMap<(i64, FastStr<'_>), u64, RandomState> = HashMap::with_hasher(RandomState::new());
            for m in locals {
                for (k, v) in m {
                    *global.entry(k).or_insert(0) += v;
                }
            }
            let mut res: Vec<(i64, &str, u64)> = global
                .into_iter()
                .map(|((u, sp), v)| (u, unsafe { std::str::from_utf8_unchecked(sp.0) }, v))
                .collect();
            res.sort_by_key(|p| Reverse(p.2));
            res.truncate(10);
            let rows: Vec<Vec<String>> = res
                .into_iter()
                .map(|(u, sp, v)| vec![u.to_string(), sp.to_string(), v.to_string()])
                .collect();
            Ok(format_rows(&["UserID", "SearchPhrase", "count"], &rows))
        }
        18 => {
            let locals: Vec<HashMap<(i64, FastStr<'_>), u64, RandomState>> = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let mut map: HashMap<(i64, FastStr<'_>), u64, RandomState> = HashMap::with_hasher(RandomState::new());
                    for i in s..e {
                        *map.entry((t.user_id[i], fstr(&t.search_phrase, i))).or_insert(0) += 1;
                    }
                    map
                })
                .collect();
            let mut global: HashMap<(i64, FastStr<'_>), u64, RandomState> = HashMap::with_hasher(RandomState::new());
            for m in locals {
                for (k, v) in m {
                    *global.entry(k).or_insert(0) += v;
                }
            }
            let rows: Vec<Vec<String>> = global
                .into_iter()
                .take(10)
                .map(|((u, sp), v)| vec![u.to_string(), unsafe { std::str::from_utf8_unchecked(sp.0) }.to_string(), v.to_string()])
                .collect();
            Ok(format_rows(&["UserID", "SearchPhrase", "len"], &rows))
        }
        19 => {
            let locals: Vec<HashMap<(i64, u8, FastStr<'_>), u64, RandomState>> = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let mut map: HashMap<(i64, u8, FastStr<'_>), u64, RandomState> = HashMap::with_hasher(RandomState::new());
                    for i in s..e {
                        let min = (t.event_time[i].rem_euclid(3600) / 60) as u8;
                        *map.entry((t.user_id[i], min, fstr(&t.search_phrase, i))).or_insert(0) += 1;
                    }
                    map
                })
                .collect();
            let mut global: HashMap<(i64, u8, FastStr<'_>), u64, RandomState> = HashMap::with_hasher(RandomState::new());
            for m in locals {
                for (k, v) in m {
                    *global.entry(k).or_insert(0) += v;
                }
            }
            let mut res: Vec<(i64, u8, &str, u64)> = global
                .into_iter()
                .map(|((u, m, sp), v)| (u, m, unsafe { std::str::from_utf8_unchecked(sp.0) }, v))
                .collect();
            res.sort_by_key(|p| Reverse(p.3));
            res.truncate(10);
            let rows: Vec<Vec<String>> = res
                .into_iter()
                .map(|(u, m, sp, v)| vec![u.to_string(), m.to_string(), sp.to_string(), v.to_string()])
                .collect();
            Ok(format_rows(&["UserID", "EventTime", "SearchPhrase", "count"], &rows))
        }
        20 => {
            let rows: Vec<Vec<String>> = chunks_for(n)
                .into_par_iter()
                .flat_map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    t.user_id[s..e]
                        .iter()
                        .filter(|&&u| u == 435090932899640449i64)
                        .map(|&u| vec![u.to_string()])
                        .collect::<Vec<_>>()
                })
                .collect();
            Ok(format_rows(&["UserID"], &rows))
        }
        21 => {
            let cnt: usize = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let finder = Finder::new(b"google");
                    let mut local_cnt = 0usize;
                    for i in s..e {
                        if t.url.len_at(i) >= 6 && finder.find(t.url.get_bytes(i)).is_some() {
                            local_cnt += 1;
                        }
                    }
                    local_cnt
                })
                .sum();
            Ok(cnt.to_string())
        }
        22 => {
            let locals: Vec<HashMap<FastStr<'_>, (usize, u64), RandomState>> = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let finder = Finder::new(b"google");
                    let mut map: HashMap<FastStr<'_>, (usize, u64), RandomState> =
                        HashMap::with_hasher(RandomState::new());
                    for i in s..e {
                        if !t.search_phrase.is_empty_at(i)
                            && t.url.len_at(i) >= 6
                            && finder.find(t.url.get_bytes(i)).is_some()
                        {
                            let url_b = t.url.get_bytes(i);
                            let entry = map.entry(fstr(&t.search_phrase, i)).or_insert((i, 0));
                            if url_b < t.url.get_bytes(entry.0) {
                                entry.0 = i;
                            }
                            entry.1 += 1;
                        }
                    }
                    map
                })
                .collect();
            let mut global: HashMap<FastStr<'_>, (usize, u64), RandomState> =
                HashMap::with_hasher(RandomState::new());
            for m in locals {
                for (k, (u_idx, cnt)) in m {
                    let entry = global.entry(k).or_insert((u_idx, 0));
                    if t.url.get_bytes(u_idx) < t.url.get_bytes(entry.0) {
                        entry.0 = u_idx;
                    }
                    entry.1 += cnt;
                }
            }
            let mut res: Vec<(&str, &str, u64)> = global
                .into_iter()
                .map(|(sp, (u_idx, cnt))| {
                    (unsafe { std::str::from_utf8_unchecked(sp.0) }, t.url.get_str(u_idx), cnt)
                })
                .collect();
            res.sort_by_key(|p| Reverse(p.2));
            res.truncate(10);
            let rows: Vec<Vec<String>> = res
                .into_iter()
                .map(|(sp, u, cnt)| vec![sp.to_string(), u.to_string(), cnt.to_string()])
                .collect();
            Ok(format_rows(&["SearchPhrase", "URL", "count"], &rows))
        }
        23 => {
            #[derive(Clone)]
            struct Acc23 {
                min_url: usize,
                min_title: usize,
                cnt: u64,
                users: HashSet<i64, RandomState>,
            }
            let locals: Vec<HashMap<FastStr<'_>, Acc23, RandomState>> = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let dot_google = Finder::new(b".google.");
                    let google_title = Finder::new(b"Google");
                    let mut map: HashMap<FastStr<'_>, Acc23, RandomState> =
                        HashMap::with_hasher(RandomState::new());
                    for i in s..e {
                        if !t.search_phrase.is_empty_at(i)
                            && t.title.len_at(i) >= 6
                            && dot_google.find(t.url.get_bytes(i)).is_none()
                            && google_title.find(t.title.get_bytes(i)).is_some()
                        {
                            let entry = map.entry(fstr(&t.search_phrase, i)).or_insert_with(|| Acc23 {
                                min_url: i,
                                min_title: i,
                                cnt: 0,
                                users: HashSet::with_hasher(RandomState::new()),
                            });
                            if t.url.get_bytes(i) < t.url.get_bytes(entry.min_url) {
                                entry.min_url = i;
                            }
                            if t.title.get_bytes(i) < t.title.get_bytes(entry.min_title) {
                                entry.min_title = i;
                            }
                            entry.cnt += 1;
                            entry.users.insert(t.user_id[i]);
                        }
                    }
                    map
                })
                .collect();
            let mut global: HashMap<FastStr<'_>, Acc23, RandomState> =
                HashMap::with_hasher(RandomState::new());
            for m in locals {
                for (k, v) in m {
                    let entry = global.entry(k).or_insert_with(|| Acc23 {
                        min_url: v.min_url,
                        min_title: v.min_title,
                        cnt: 0,
                        users: HashSet::with_hasher(RandomState::new()),
                    });
                    if t.url.get_bytes(v.min_url) < t.url.get_bytes(entry.min_url) {
                        entry.min_url = v.min_url;
                    }
                    if t.title.get_bytes(v.min_title) < t.title.get_bytes(entry.min_title) {
                        entry.min_title = v.min_title;
                    }
                    entry.cnt += v.cnt;
                    entry.users.extend(v.users);
                }
            }
            let mut res: Vec<(&str, Acc23)> = global
                .into_iter()
                .map(|(sp, a)| (unsafe { std::str::from_utf8_unchecked(sp.0) }, a))
                .collect();
            res.sort_by_key(|p| Reverse(p.1.cnt));
            res.truncate(10);
            let rows: Vec<Vec<String>> = res
                .into_iter()
                .map(|(sp, a)| {
                    vec![
                        sp.to_string(),
                        t.url.get_str(a.min_url).to_string(),
                        t.title.get_str(a.min_title).to_string(),
                        a.cnt.to_string(),
                        a.users.len().to_string(),
                    ]
                })
                .collect();
            Ok(format_rows(&["SearchPhrase", "URL", "Title", "count", "UserID"], &rows))
        }
        24 => {
            let mut matches: Vec<(i64, usize)> = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let finder = Finder::new(b"google");
                    let mut local: Vec<(i64, usize)> = Vec::new();
                    for i in s..e {
                        if t.url.len_at(i) >= 6 && finder.find(t.url.get_bytes(i)).is_some() {
                            if local.len() < 10 || t.event_time[i] < local.last().unwrap().0 {
                                local.push((t.event_time[i], i));
                                local.sort_by_key(|p| p.0);
                                local.truncate(10);
                            }
                        }
                    }
                    local
                })
                .flatten()
                .collect();
            matches.sort_by_key(|p| p.0);
            matches.truncate(10);
            let indices: Vec<usize> = matches.into_iter().map(|(_, i)| i).collect();
            crate::loader::read_full_rows_by_indices(std::path::Path::new("hits.parquet"), &indices)
        }
        25 => {
            let mut matches: Vec<(i64, usize)> = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let mut local: Vec<(i64, usize)> = Vec::new();
                    for i in s..e {
                        if !t.search_phrase.is_empty_at(i) {
                            if local.len() < 10 || t.event_time[i] < local.last().unwrap().0 {
                                local.push((t.event_time[i], i));
                                local.sort_by_key(|p| p.0);
                                local.truncate(10);
                            }
                        }
                    }
                    local
                })
                .flatten()
                .collect();
            matches.sort_by_key(|p| p.0);
            matches.truncate(10);
            let rows: Vec<Vec<String>> = matches
                .into_iter()
                .map(|(_, i)| vec![t.search_phrase.get_str(i).to_string()])
                .collect();
            Ok(format_rows(&["SearchPhrase"], &rows))
        }
        26 => {
            let mut matches: Vec<usize> = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let mut local: Vec<usize> = Vec::new();
                    for i in s..e {
                        if !t.search_phrase.is_empty_at(i) {
                            if local.len() < 10
                                || t.search_phrase.get_bytes(i)
                                    < t.search_phrase.get_bytes(*local.last().unwrap())
                            {
                                local.push(i);
                                local.sort_by(|&a, &b| {
                                    t.search_phrase.get_bytes(a).cmp(t.search_phrase.get_bytes(b))
                                });
                                local.truncate(10);
                            }
                        }
                    }
                    local
                })
                .flatten()
                .collect();
            matches.sort_by(|&a, &b| t.search_phrase.get_bytes(a).cmp(t.search_phrase.get_bytes(b)));
            matches.truncate(10);
            let rows: Vec<Vec<String>> = matches
                .into_iter()
                .map(|i| vec![t.search_phrase.get_str(i).to_string()])
                .collect();
            Ok(format_rows(&["SearchPhrase"], &rows))
        }
        27 => {
            let mut matches: Vec<(i64, usize)> = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let mut local: Vec<(i64, usize)> = Vec::new();
                    for i in s..e {
                        if !t.search_phrase.is_empty_at(i) {
                            let cand = (t.event_time[i], i);
                            let better = local.len() < 10 || match local.last() {
                                None => true,
                                Some(&(lt, li)) => {
                                    cand.0 < lt
                                        || (cand.0 == lt
                                            && t.search_phrase.get_bytes(i)
                                                < t.search_phrase.get_bytes(li))
                                }
                            };
                            if better {
                                local.push(cand);
                                local.sort_by(|a, b| {
                                    a.0.cmp(&b.0).then_with(|| {
                                        t.search_phrase.get_bytes(a.1).cmp(t.search_phrase.get_bytes(b.1))
                                    })
                                });
                                local.truncate(10);
                            }
                        }
                    }
                    local
                })
                .flatten()
                .collect();
            matches.sort_by(|a, b| {
                a.0.cmp(&b.0)
                    .then_with(|| t.search_phrase.get_bytes(a.1).cmp(t.search_phrase.get_bytes(b.1)))
            });
            matches.truncate(10);
            let rows: Vec<Vec<String>> = matches
                .into_iter()
                .map(|(_, i)| vec![t.search_phrase.get_str(i).to_string()])
                .collect();
            Ok(format_rows(&["SearchPhrase"], &rows))
        }
        28 => {
            let locals: Vec<HashMap<u32, (u64, u64), RandomState>> = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let mut map: HashMap<u32, (u64, u64), RandomState> =
                        HashMap::with_hasher(RandomState::new());
                    for i in s..e {
                        let len = t.url.len_at(i) as u64;
                        if len > 0 {
                            let entry = map.entry(t.counter_id[i]).or_insert((0, 0));
                            entry.0 += len;
                            entry.1 += 1;
                        }
                    }
                    map
                })
                .collect();
            let mut global: HashMap<u32, (u64, u64), RandomState> =
                HashMap::with_hasher(RandomState::new());
            for m in locals {
                for (k, (sum_l, cnt)) in m {
                    let entry = global.entry(k).or_insert((0, 0));
                    entry.0 += sum_l;
                    entry.1 += cnt;
                }
            }
            let mut res: Vec<(u32, f64, u64)> = global
                .into_iter()
                .filter(|(_, (_, cnt))| *cnt > 100_000)
                .map(|(k, (sum_l, cnt))| (k, sum_l as f64 / cnt as f64, cnt))
                .collect();
            res.sort_by(|a, b| b.1.partial_cmp(&a.1).unwrap());
            res.truncate(25);
            let rows: Vec<Vec<String>> = res
                .into_iter()
                .map(|(k, avg_l, cnt)| vec![k.to_string(), format!("{:.6}", avg_l), cnt.to_string()])
                .collect();
            Ok(format_rows(&["CounterID", "l", "c"], &rows))
        }
        29 => {
            let locals: Vec<HashMap<FastStr<'_>, (u64, usize, u64), RandomState>> = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let mut map: HashMap<FastStr<'_>, (u64, usize, u64), RandomState> =
                        HashMap::with_hasher(RandomState::new());
                    for i in s..e {
                        let len = t.referer.len_at(i) as u64;
                        if len > 0 {
                            let entry = map
                                .entry(fstr(&t.referer_domain, i))
                                .or_insert((0, i, 0));
                            entry.0 += len;
                            if t.referer.get_bytes(i) < t.referer.get_bytes(entry.1) {
                                entry.1 = i;
                            }
                            entry.2 += 1;
                        }
                    }
                    map
                })
                .collect();
            let mut global: HashMap<FastStr<'_>, (u64, usize, u64), RandomState> =
                HashMap::with_hasher(RandomState::new());
            for m in locals {
                for (k, (sum_l, min_idx, cnt)) in m {
                    let entry = global.entry(k).or_insert((0, min_idx, 0));
                    entry.0 += sum_l;
                    if t.referer.get_bytes(min_idx) < t.referer.get_bytes(entry.1) {
                        entry.1 = min_idx;
                    }
                    entry.2 += cnt;
                }
            }
            let mut res: Vec<(&str, f64, &str, u64)> = global
                .into_iter()
                .filter(|(_, (_, _, cnt))| *cnt > 100_000)
                .map(|(k, (sum_l, min_idx, cnt))| {
                    (
                        unsafe { std::str::from_utf8_unchecked(k.0) },
                        sum_l as f64 / cnt as f64,
                        t.referer.get_str(min_idx),
                        cnt,
                    )
                })
                .collect();
            res.sort_by(|a, b| b.1.partial_cmp(&a.1).unwrap());
            res.truncate(25);
            let rows: Vec<Vec<String>> = res
                .into_iter()
                .map(|(k, avg_l, min_r, cnt)| {
                    vec![k.to_string(), format!("{:.6}", avg_l), min_r.to_string(), cnt.to_string()]
                })
                .collect();
            Ok(format_rows(&["k", "l", "min_referer", "c"], &rows))
        }
        30 => {
            let sum_w: i64 = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    t.resolution_width[s..e].iter().map(|&v| v as i64).sum::<i64>()
                })
                .sum();
            let headers: Vec<String> = (0..90).map(|i| format!("c_{}", i)).collect();
            let vals: Vec<String> = (0..90i64)
                .map(|i| (sum_w + i * (n as i64)).to_string())
                .collect();
            let mut out = headers.join("\t");
            out.push('\n');
            out.push_str(&vals.join("\t"));
            out.push('\n');
            Ok(out)
        }
        31 => {
            let locals: Vec<HashMap<(u8, i32), (u64, u64, u64), RandomState>> = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let mut map: HashMap<(u8, i32), (u64, u64, u64), RandomState> =
                        HashMap::with_hasher(RandomState::new());
                    for i in s..e {
                        if !t.search_phrase.is_empty_at(i) {
                            let entry = map
                                .entry((t.search_engine_id[i], t.client_ip[i]))
                                .or_insert((0, 0, 0));
                            entry.0 += 1;
                            entry.1 += t.is_refresh[i] as u64;
                            entry.2 += t.resolution_width[i] as u64;
                        }
                    }
                    map
                })
                .collect();
            let mut global: HashMap<(u8, i32), (u64, u64, u64), RandomState> =
                HashMap::with_hasher(RandomState::new());
            for m in locals {
                for (k, v) in m {
                    let entry = global.entry(k).or_insert((0, 0, 0));
                    entry.0 += v.0;
                    entry.1 += v.1;
                    entry.2 += v.2;
                }
            }
            let mut res: Vec<((u8, i32), (u64, u64, u64))> = global.into_iter().collect();
            res.sort_by_key(|p| Reverse(p.1 .0));
            res.truncate(10);
            let rows: Vec<Vec<String>> = res
                .into_iter()
                .map(|((se, ip), (cnt, ref_sum, res_sum))| {
                    vec![
                        se.to_string(),
                        ip.to_string(),
                        cnt.to_string(),
                        ref_sum.to_string(),
                        format!("{:.6}", res_sum as f64 / cnt as f64),
                    ]
                })
                .collect();
            Ok(format_rows(
                &["SearchEngineID", "ClientIP", "c", "IsRefreshSum", "AvgResolutionWidth"],
                &rows,
            ))
        }
        32 => {
            let locals: Vec<HashMap<(i64, i32), (u64, u64, u64), RandomState>> = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let mut map: HashMap<(i64, i32), (u64, u64, u64), RandomState> =
                        HashMap::with_hasher(RandomState::new());
                    for i in s..e {
                        if !t.search_phrase.is_empty_at(i) {
                            let entry = map
                                .entry((t.watch_id[i], t.client_ip[i]))
                                .or_insert((0, 0, 0));
                            entry.0 += 1;
                            entry.1 += t.is_refresh[i] as u64;
                            entry.2 += t.resolution_width[i] as u64;
                        }
                    }
                    map
                })
                .collect();
            let mut global: HashMap<(i64, i32), (u64, u64, u64), RandomState> =
                HashMap::with_hasher(RandomState::new());
            for m in locals {
                for (k, v) in m {
                    let entry = global.entry(k).or_insert((0, 0, 0));
                    entry.0 += v.0;
                    entry.1 += v.1;
                    entry.2 += v.2;
                }
            }
            let mut res: Vec<((i64, i32), (u64, u64, u64))> = global.into_iter().collect();
            res.sort_by_key(|p| Reverse(p.1 .0));
            res.truncate(10);
            let rows: Vec<Vec<String>> = res
                .into_iter()
                .map(|((wid, ip), (cnt, ref_sum, res_sum))| {
                    vec![
                        wid.to_string(),
                        ip.to_string(),
                        cnt.to_string(),
                        ref_sum.to_string(),
                        format!("{:.6}", res_sum as f64 / cnt as f64),
                    ]
                })
                .collect();
            Ok(format_rows(
                &["WatchID", "ClientIP", "c", "IsRefreshSum", "AvgResolutionWidth"],
                &rows,
            ))
        }
        33 => {
            let locals: Vec<HashMap<(i64, i32), (u64, u64, u64), RandomState>> = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let mut map: HashMap<(i64, i32), (u64, u64, u64), RandomState> =
                        HashMap::with_hasher(RandomState::new());
                    for i in s..e {
                        let entry = map
                            .entry((t.watch_id[i], t.client_ip[i]))
                            .or_insert((0, 0, 0));
                        entry.0 += 1;
                        entry.1 += t.is_refresh[i] as u64;
                        entry.2 += t.resolution_width[i] as u64;
                    }
                    map
                })
                .collect();
            let mut global: HashMap<(i64, i32), (u64, u64, u64), RandomState> =
                HashMap::with_capacity_and_hasher(n / 2, RandomState::new());
            for m in locals {
                for (k, v) in m {
                    let entry = global.entry(k).or_insert((0, 0, 0));
                    entry.0 += v.0;
                    entry.1 += v.1;
                    entry.2 += v.2;
                }
            }
            let mut res: Vec<((i64, i32), (u64, u64, u64))> = global.into_iter().collect();
            res.sort_by_key(|p| Reverse(p.1 .0));
            res.truncate(10);
            let rows: Vec<Vec<String>> = res
                .into_iter()
                .map(|((wid, ip), (cnt, ref_sum, res_sum))| {
                    vec![
                        wid.to_string(),
                        ip.to_string(),
                        cnt.to_string(),
                        ref_sum.to_string(),
                        format!("{:.6}", res_sum as f64 / cnt as f64),
                    ]
                })
                .collect();
            Ok(format_rows(
                &["WatchID", "ClientIP", "c", "IsRefreshSum", "AvgResolutionWidth"],
                &rows,
            ))
        }
        34 | 35 => {
            let locals: Vec<HashMap<FastStr<'_>, u64, RandomState>> = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let mut map: HashMap<FastStr<'_>, u64, RandomState> =
                        HashMap::with_hasher(RandomState::new());
                    for i in s..e {
                        *map.entry(fstr(&t.url, i)).or_insert(0) += 1;
                    }
                    map
                })
                .collect();
            let mut global: HashMap<FastStr<'_>, u64, RandomState> =
                HashMap::with_capacity_and_hasher(20_000_000, RandomState::new());
            for m in locals {
                for (k, v) in m {
                    *global.entry(k).or_insert(0) += v;
                }
            }
            let mut res: Vec<(&str, u64)> = global
                .into_iter()
                .map(|(k, v)| (unsafe { std::str::from_utf8_unchecked(k.0) }, v))
                .collect();
            res.sort_by_key(|p| Reverse(p.1));
            res.truncate(10);
            if q_id == 34 {
                let rows: Vec<Vec<String>> = res
                    .into_iter()
                    .map(|(u, cnt)| vec![u.to_string(), cnt.to_string()])
                    .collect();
                Ok(format_rows(&["URL", "c"], &rows))
            } else {
                let rows: Vec<Vec<String>> = res
                    .into_iter()
                    .map(|(u, cnt)| vec![u.to_string(), cnt.to_string(), "1".to_string()])
                    .collect();
                Ok(format_rows(&["URL", "c", "1"], &rows))
            }
        }
        36 => {
            let locals: Vec<HashMap<i32, u64, RandomState>> = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let mut map: HashMap<i32, u64, RandomState> =
                        HashMap::with_hasher(RandomState::new());
                    for &ip in &t.client_ip[s..e] {
                        *map.entry(ip).or_insert(0) += 1;
                    }
                    map
                })
                .collect();
            let mut global: HashMap<i32, u64, RandomState> =
                HashMap::with_capacity_and_hasher(4_000_000, RandomState::new());
            for m in locals {
                for (k, v) in m {
                    *global.entry(k).or_insert(0) += v;
                }
            }
            let mut res: Vec<(i32, u64)> = global.into_iter().collect();
            res.sort_by_key(|p| Reverse(p.1));
            res.truncate(10);
            let rows: Vec<Vec<String>> = res
                .into_iter()
                .map(|(ip, cnt)| {
                    vec![
                        ip.to_string(),
                        cnt.to_string(),
                        (ip - 1).to_string(),
                        (ip - 2).to_string(),
                        (ip - 3).to_string(),
                    ]
                })
                .collect();
            Ok(format_rows(
                &["ClientIP", "c", "ClientIP_minus_1", "ClientIP_minus_2", "ClientIP_minus_3"],
                &rows,
            ))
        }
        37 => {
            const D_START: i32 = 15_887; // 2013-07-01
            const D_END: i32 = 15_917;   // 2013-07-31
            let locals: Vec<HashMap<FastStr<'_>, u64, RandomState>> = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let mut map: HashMap<FastStr<'_>, u64, RandomState> =
                        HashMap::with_hasher(RandomState::new());
                    for i in s..e {
                        if t.counter_id[i] == 62
                            && t.is_refresh[i] == 0
                            && t.dont_count_hits[i] == 0
                            && (D_START..=D_END).contains(&t.event_date[i])
                            && !t.url.is_empty_at(i)
                        {
                            *map.entry(fstr(&t.url, i)).or_insert(0) += 1;
                        }
                    }
                    map
                })
                .collect();
            let mut global: HashMap<FastStr<'_>, u64, RandomState> =
                HashMap::with_hasher(RandomState::new());
            for m in locals {
                for (k, v) in m {
                    *global.entry(k).or_insert(0) += v;
                }
            }
            let mut res: Vec<(&str, u64)> = global
                .into_iter()
                .map(|(k, v)| (unsafe { std::str::from_utf8_unchecked(k.0) }, v))
                .collect();
            res.sort_by_key(|p| Reverse(p.1));
            res.truncate(10);
            let rows: Vec<Vec<String>> = res
                .into_iter()
                .map(|(u, cnt)| vec![u.to_string(), cnt.to_string()])
                .collect();
            Ok(format_rows(&["URL", "PageViews"], &rows))
        }
        38 => {
            const D_START: i32 = 15_887;
            const D_END: i32 = 15_917;
            let locals: Vec<HashMap<FastStr<'_>, u64, RandomState>> = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let mut map: HashMap<FastStr<'_>, u64, RandomState> =
                        HashMap::with_hasher(RandomState::new());
                    for i in s..e {
                        if t.counter_id[i] == 62
                            && t.is_refresh[i] == 0
                            && t.dont_count_hits[i] == 0
                            && (D_START..=D_END).contains(&t.event_date[i])
                            && !t.title.is_empty_at(i)
                        {
                            *map.entry(fstr(&t.title, i)).or_insert(0) += 1;
                        }
                    }
                    map
                })
                .collect();
            let mut global: HashMap<FastStr<'_>, u64, RandomState> =
                HashMap::with_hasher(RandomState::new());
            for m in locals {
                for (k, v) in m {
                    *global.entry(k).or_insert(0) += v;
                }
            }
            let mut res: Vec<(&str, u64)> = global
                .into_iter()
                .map(|(k, v)| (unsafe { std::str::from_utf8_unchecked(k.0) }, v))
                .collect();
            res.sort_by_key(|p| Reverse(p.1));
            res.truncate(10);
            let rows: Vec<Vec<String>> = res
                .into_iter()
                .map(|(title, cnt)| vec![title.to_string(), cnt.to_string()])
                .collect();
            Ok(format_rows(&["Title", "PageViews"], &rows))
        }
        39 => {
            const D_START: i32 = 15_887;
            const D_END: i32 = 15_917;
            let locals: Vec<HashMap<FastStr<'_>, u64, RandomState>> = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let mut map: HashMap<FastStr<'_>, u64, RandomState> =
                        HashMap::with_hasher(RandomState::new());
                    for i in s..e {
                        if t.counter_id[i] == 62
                            && t.is_refresh[i] == 0
                            && t.is_link[i] != 0
                            && t.is_download[i] == 0
                            && (D_START..=D_END).contains(&t.event_date[i])
                        {
                            *map.entry(fstr(&t.url, i)).or_insert(0) += 1;
                        }
                    }
                    map
                })
                .collect();
            let mut global: HashMap<FastStr<'_>, u64, RandomState> =
                HashMap::with_hasher(RandomState::new());
            for m in locals {
                for (k, v) in m {
                    *global.entry(k).or_insert(0) += v;
                }
            }
            let mut res: Vec<(&str, u64)> = global
                .into_iter()
                .map(|(k, v)| (unsafe { std::str::from_utf8_unchecked(k.0) }, v))
                .collect();
            res.sort_by_key(|p| Reverse(p.1));
            let rows: Vec<Vec<String>> = res
                .into_iter()
                .skip(1000)
                .take(10)
                .map(|(u, cnt)| vec![u.to_string(), cnt.to_string()])
                .collect();
            Ok(format_rows(&["URL", "PageViews"], &rows))
        }
        40 => {
            const D_START: i32 = 15_887;
            const D_END: i32 = 15_917;
            type Key40<'a> = (i8, u8, u8, FastStr<'a>, FastStr<'a>);
            let locals: Vec<HashMap<Key40<'_>, u64, RandomState>> = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let mut map: HashMap<Key40<'_>, u64, RandomState> =
                        HashMap::with_hasher(RandomState::new());
                    for i in s..e {
                        if t.counter_id[i] == 62
                            && t.is_refresh[i] == 0
                            && (D_START..=D_END).contains(&t.event_date[i])
                        {
                            let src = if t.search_engine_id[i] == 0 && t.adv_engine_id[i] == 0 {
                                fstr(&t.referer, i)
                            } else {
                                FastStr(b"")
                            };
                            *map.entry((
                                t.trafic_source_id[i],
                                t.search_engine_id[i],
                                t.adv_engine_id[i],
                                src,
                                fstr(&t.url, i),
                            ))
                            .or_insert(0) += 1;
                        }
                    }
                    map
                })
                .collect();
            let mut global: HashMap<Key40<'_>, u64, RandomState> =
                HashMap::with_hasher(RandomState::new());
            for m in locals {
                for (k, v) in m {
                    *global.entry(k).or_insert(0) += v;
                }
            }
            let mut res: Vec<(Key40<'_>, u64)> = global.into_iter().collect();
            res.sort_by_key(|p| Reverse(p.1));
            let rows: Vec<Vec<String>> = res
                .into_iter()
                .skip(1000)
                .take(10)
                .map(|((ts, se, ae, src, u), cnt)| {
                    vec![
                        ts.to_string(),
                        se.to_string(),
                        ae.to_string(),
                        unsafe { std::str::from_utf8_unchecked(src.0) }.to_string(),
                        unsafe { std::str::from_utf8_unchecked(u.0) }.to_string(),
                        cnt.to_string(),
                    ]
                })
                .collect();
            Ok(format_rows(
                &["TraficSourceID", "SearchEngineID", "AdvEngineID", "Src", "URL", "PageViews"],
                &rows,
            ))
        }
        41 => {
            const D_START: i32 = 15_887;
            const D_END: i32 = 15_917;
            let locals: Vec<HashMap<(i64, i32), u64, RandomState>> = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let mut map: HashMap<(i64, i32), u64, RandomState> =
                        HashMap::with_hasher(RandomState::new());
                    for i in s..e {
                        if t.counter_id[i] == 62
                            && t.is_refresh[i] == 0
                            && t.referer_hash[i] == 3594120000172545465i64
                            && (t.trafic_source_id[i] == -1 || t.trafic_source_id[i] == 6)
                            && (D_START..=D_END).contains(&t.event_date[i])
                        {
                            *map.entry((t.url_hash[i], t.event_date[i])).or_insert(0) += 1;
                        }
                    }
                    map
                })
                .collect();
            let mut global: HashMap<(i64, i32), u64, RandomState> =
                HashMap::with_hasher(RandomState::new());
            for m in locals {
                for (k, v) in m {
                    *global.entry(k).or_insert(0) += v;
                }
            }
            let mut res: Vec<((i64, i32), u64)> = global.into_iter().collect();
            res.sort_by_key(|p| Reverse(p.1));
            let rows: Vec<Vec<String>> = res
                .into_iter()
                .skip(100)
                .take(10)
                .map(|((uh, ed), cnt)| {
                    let date_str =
                        chrono::NaiveDate::from_num_days_from_ce_opt(ed + 719_163).unwrap();
                    vec![uh.to_string(), date_str.to_string(), cnt.to_string()]
                })
                .collect();
            Ok(format_rows(&["URLHash", "EventDate", "PageViews"], &rows))
        }
        42 => {
            const D_START: i32 = 15_887;
            const D_END: i32 = 15_917;
            let locals: Vec<HashMap<(u16, u16), u64, RandomState>> = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let mut map: HashMap<(u16, u16), u64, RandomState> =
                        HashMap::with_hasher(RandomState::new());
                    for i in s..e {
                        if t.counter_id[i] == 62
                            && t.is_refresh[i] == 0
                            && t.dont_count_hits[i] == 0
                            && t.url_hash[i] == 2868770270353813622i64
                            && (D_START..=D_END).contains(&t.event_date[i])
                        {
                            *map.entry((t.window_client_width[i], t.window_client_height[i]))
                                .or_insert(0) += 1;
                        }
                    }
                    map
                })
                .collect();
            let mut global: HashMap<(u16, u16), u64, RandomState> =
                HashMap::with_hasher(RandomState::new());
            for m in locals {
                for (k, v) in m {
                    *global.entry(k).or_insert(0) += v;
                }
            }
            let mut res: Vec<((u16, u16), u64)> = global.into_iter().collect();
            res.sort_by_key(|p| Reverse(p.1));
            let rows: Vec<Vec<String>> = res
                .into_iter()
                .skip(10000)
                .take(10)
                .map(|((w, h), cnt)| vec![w.to_string(), h.to_string(), cnt.to_string()])
                .collect();
            Ok(format_rows(&["WindowClientWidth", "WindowClientHeight", "PageViews"], &rows))
        }
        43 => {
            const D_START: i32 = 15_900; // 2013-07-14
            const D_END: i32 = 15_901;   // 2013-07-15
            let locals: Vec<HashMap<i64, u64, RandomState>> = chunks_for(n)
                .into_par_iter()
                .map(|c| {
                    let (s, e) = chunk_bounds(c, n);
                    let mut map: HashMap<i64, u64, RandomState> =
                        HashMap::with_hasher(RandomState::new());
                    for i in s..e {
                        if t.counter_id[i] == 62
                            && t.is_refresh[i] == 0
                            && t.dont_count_hits[i] == 0
                            && (D_START..=D_END).contains(&t.event_date[i])
                        {
                            let minute_bucket = t.event_time[i].div_euclid(60) * 60;
                            *map.entry(minute_bucket).or_insert(0) += 1;
                        }
                    }
                    map
                })
                .collect();
            let mut global: HashMap<i64, u64, RandomState> =
                HashMap::with_hasher(RandomState::new());
            for m in locals {
                for (k, v) in m {
                    *global.entry(k).or_insert(0) += v;
                }
            }
            let mut res: Vec<(i64, u64)> = global.into_iter().collect();
            res.sort_by_key(|p| p.0);
            let rows: Vec<Vec<String>> = res
                .into_iter()
                .skip(1000)
                .take(10)
                .map(|(ts, cnt)| {
                    let dt = chrono::DateTime::from_timestamp(ts, 0)
                        .unwrap()
                        .format("%Y-%m-%d %H:%M:%S");
                    vec![dt.to_string(), cnt.to_string()]
                })
                .collect();
            Ok(format_rows(&["M", "PageViews"], &rows))
        }
        _ => Err("Unknown query".to_string()),
    }
}
