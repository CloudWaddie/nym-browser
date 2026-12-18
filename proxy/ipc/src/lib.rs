#[cfg(windows)]
mod windows;
#[cfg(windows)]
pub use windows::*;

pub async fn write_payload(
    writer: &mut tokio::io::WriteHalf<Stream>,
    payload: &[u8],
) -> std::io::Result<()> {
    use tokio::io::AsyncWriteExt;
    #[cfg(windows)]
    for message in payload.chunks(8192) {
        writer.write_all(message).await?;
    }
    #[cfg(unix)]
    writer.write_all(payload).await?;
    Ok(())
}

#[cfg(unix)]
pub use tokio::net::{UnixStream as Stream, unix::SocketAddr};

#[cfg(unix)]
pub fn peer_addr(stream: &Stream) -> std::io::Result<SocketAddr> {
    stream.peer_addr()
}

#[cfg(unix)]
pub struct Listener(tokio::net::UnixListener);

#[cfg(unix)]
impl Listener {
    pub fn bind(path: impl AsRef<std::path::Path>) -> std::io::Result<Self> {
        tokio::net::UnixListener::bind(path).map(Self)
    }

    pub async fn accept(&mut self) -> std::io::Result<(Stream, SocketAddr)> {
        self.0.accept().await
    }
}
