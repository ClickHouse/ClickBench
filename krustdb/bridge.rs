//! Unix socket transport for ClickBench. One long-lived reader per server.
//! The real krustdb --column-store process handles every SQL statement.
//! Each client times connect, send, execution and receipt of the full reply.
use std::{
    env, fs::{self, OpenOptions}, io::{self, BufRead, BufReader, Read, Write},
    net::Shutdown, os::unix::net::{UnixListener, UnixStream},
    path::Path, process::{Child, ChildStdin, ChildStdout, Command, Stdio},
    time::{Duration, Instant},
};

const SOCKET: &str = "state/control.sock";
const LIMIT: u64 = 1024 * 1024;
type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;

struct Reader {
    child: Child,
    input: ChildStdin,
    output: BufReader<ChildStdout>,
}
impl Reader {
    fn start() -> Result<Self> {
        let mut child = Command::new("./krustdb").args(["--column-store", "hits"])
            .stdin(Stdio::piped()).stdout(Stdio::piped()).spawn()?;
        let input = child.stdin.take().ok_or("missing input")?;
        let output = BufReader::new(child.stdout.take().ok_or("missing output")?);
        let mut reader = Self { child, input, output };
        // Bind the schema but read no data pages before the cold request.
        let reply = reader.send(b"SELECT 1 FROM hits LIMIT 0")?;
        if !reply.starts_with(b"{\"columns\"") || !reply.ends_with(b"\"rows\":[]}\n") {
            return Err("archive failed its readiness check".into());
        }
        Ok(reader)
    }

    fn send(&mut self, sql: &[u8]) -> Result<Vec<u8>> {
        self.input.write_all(sql)?;
        self.input.write_all(b"\n")?;
        self.input.flush()?;
        let mut reply = Vec::new();
        self.output.read_until(b'\n', &mut reply)?;
        if !reply.ends_with(b"\n") { return Err("archive process stopped".into()); }
        Ok(reply)
    }
}
impl Drop for Reader {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

fn listen() -> Result<()> {
    let listener = UnixListener::bind(SOCKET)?;
    let mut reader = None;
    let mut requests = 0;
    for peer in listener.incoming() {
        let mut peer = peer?;
        peer.set_read_timeout(Some(Duration::from_secs(15)))?;
        let mut req = Vec::new();
        if (&mut peer).take(LIMIT+1).read_to_end(&mut req).is_err() || req.len() as u64 > LIMIT { continue; }
        match req.as_slice() {
            b"stop" => {
                drop(reader.take());
                fs::remove_file(SOCKET)?;
                let _ = peer.write_all(b"stopped\n");
                return Ok(());
            }
            b"check" => {
                if reader.is_none() && Path::new("hits/columns").is_file() {
                    reader = Some(Reader::start()?);
                }
                let status: &[u8] = match reader.as_mut() {
                    Some(r) => {
                        if r.child.try_wait()?.is_some() { return Err("archive process exited".into()); }
                        b"ready\n"
                    }
                    _ => b"awaiting import\n",
                };
                let _ = peer.write_all(status);
            }
            [b'Q', sql @ ..] if !sql.is_empty() && !sql.contains(&b'\n') => {
                if let Some(reader) = reader.as_mut() {
                    requests += 1;
                    let data = reader.send(sql)?;
                    // Send even the error response. A closed client must not
                    // cause any later query to pick up a stale reply.
                    let _ = peer.write_all(&data);
                }
            }
            _ => {}
        }
    }
    eprintln!("server disconnected after {requests} requests");
    Ok(())
}

fn exchange(req: &[u8]) -> Result<Vec<u8>> {
    let mut stream = UnixStream::connect(SOCKET)?;
    stream.set_read_timeout(Some(Duration::from_secs(300)))?;
    stream.write_all(req)?;
    stream.shutdown(Shutdown::Write)?;
    let mut reply = Vec::new();
    stream.read_to_end(&mut reply)?;
    Ok(reply)
}

fn run() -> Result<()> {
    let role = env::args().nth(1).ok_or("expected start, check, query, stop or serve")?;
    match role.as_str() {
        "serve" => listen()?,
        "start" => {
            if Path::new(SOCKET).exists() {
                if exchange(b"check").is_ok() { return Ok(()); }
                fs::remove_file(SOCKET)?;
            }
            let log = OpenOptions::new().append(true).create(true).open("state/server.log")?;
            Command::new(env::current_exe()?).arg("serve").stdin(Stdio::null())
                .stdout(Stdio::null()).stderr(log).spawn()?;
        }
        "check" => {
            let reply = exchange(b"check")?;
            let expected: &[u8] = if Path::new("hits/columns").is_file() { b"ready\n" } else { b"awaiting import\n" };
            if reply != expected { return Err("unexpected server status".into()); }
        }
        "stop" => {
            if Path::new(SOCKET).exists() && exchange(b"stop")? != b"stopped\n" {
                return Err("server did not stop".into());
            }
        }
        "query" => {
            let mut query = String::new();
            io::stdin().read_line(&mut query)?;
            let sql = query.trim_end_matches(['\r','\n']);
            if sql.is_empty() || sql.len()+1 > LIMIT as usize { return Err("invalid query size".into()); }
            let mut input = Vec::with_capacity(sql.len()+1);
            input.push(b'Q');
            input.extend_from_slice(sql.as_bytes());
            let start = Instant::now();
            let data = exchange(&input)?;
            if !data.starts_with(b"{\"columns\"") || !data.ends_with(b"}\n") {
                return Err(format!("empty or error response: {}",String::from_utf8_lossy(&data[..data.len().min(240)])).into());
            }
            io::stdout().lock().write_all(&data)?;
            let elapsed = start.elapsed().as_secs_f64();
            eprintln!("{elapsed:.9}");
        }
        _ => return Err("unknown action".into()),
    }
    Ok(())
}

fn main() {
    if let Err(e) = run() {
        eprintln!("{e}");
        std::process::exit(1);
    }
}
