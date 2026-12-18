use futures::{FutureExt, StreamExt, future::BoxFuture, stream::FuturesUnordered};
use nym_windows::security::{
    AbsoluteSecurityDescriptor, AccessMode, AceFlags, Acl, ExplicitAccess, FileAccessRights,
    SecurityAttributes, SecurityInfo, SecurityObjectType, Sid, Trustee, TrusteeType,
    set_named_security_info,
};
use std::{io, os::windows::io::AsRawHandle, path::Path};
pub use tokio::net::windows::named_pipe::NamedPipeServer as Stream;
use tokio::net::windows::named_pipe::{PipeMode, ServerOptions};
use windows_sys::Win32::System::Pipes::{
    GetNamedPipeClientProcessId, PIPE_READMODE_BYTE, SetNamedPipeHandleState,
};

fn user_acl(inheritance: AceFlags) -> nym_windows::security::Result<Acl> {
    Acl::new(vec![ExplicitAccess::new(
        Trustee::new(Sid::current_user()?, TrusteeType::User),
        AccessMode::SetAccess,
        FileAccessRights::FILE_ALL_ACCESS.into(),
        inheritance,
    )])
}

pub fn protect_directory(path: &Path) -> nym_windows::security::Result<()> {
    let acl = user_acl(AceFlags::OBJECT_INHERIT_ACE | AceFlags::CONTAINER_INHERIT_ACE)?;
    set_named_security_info(
        path,
        SecurityObjectType::FileObject,
        SecurityInfo::DACL | SecurityInfo::PROTECTED_DACL,
        None,
        None,
        Some(&acl),
    )
}

pub type SocketAddr = u32;

pub fn peer_addr(stream: &Stream) -> io::Result<SocketAddr> {
    let mut pid = 0;
    if unsafe { GetNamedPipeClientProcessId(stream.as_raw_handle(), &mut pid) } == 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(pid)
}

pub struct Listener {
    name: String,
    security: SecurityAttributes,
    pending: FuturesUnordered<BoxFuture<'static, io::Result<Stream>>>,
}

impl Listener {
    pub fn bind(path: impl AsRef<Path>) -> io::Result<Self> {
        let name = path.as_ref().to_str().unwrap_or_default();
        if !name.strip_prefix(r"\\.\pipe\nym-").is_some_and(|id| {
            id.len() == 32 && id.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
        }) {
            return Err(io::ErrorKind::InvalidInput.into());
        }
        let mut descriptor = AbsoluteSecurityDescriptor::new()?;
        descriptor.set_dacl(user_acl(AceFlags::NO_INHERITANCE)?)?;
        let mut listener = Self {
            name: name.to_owned(),
            security: SecurityAttributes::new(descriptor),
            pending: FuturesUnordered::new(),
        };
        for index in 0..8 {
            listener.listen(index == 0)?;
        }
        Ok(listener)
    }

    fn listen(&mut self, first: bool) -> io::Result<()> {
        let pipe = unsafe {
            ServerOptions::new()
                .pipe_mode(PipeMode::Message)
                .reject_remote_clients(true)
                .first_pipe_instance(first)
                .create_with_security_attributes_raw(
                    &self.name,
                    self.security.as_mut_ptr().cast(),
                )?
        };
        if unsafe {
            SetNamedPipeHandleState(
                pipe.as_raw_handle(),
                &PIPE_READMODE_BYTE,
                std::ptr::null(),
                std::ptr::null(),
            )
        } == 0
        {
            return Err(io::Error::last_os_error());
        }
        self.pending.push(
            async move {
                pipe.connect().await?;
                Ok(pipe)
            }
            .boxed(),
        );
        Ok(())
    }

    pub async fn accept(&mut self) -> io::Result<(Stream, SocketAddr)> {
        loop {
            let connected = self.pending.next().await.unwrap();
            self.listen(false)?;
            match connected.and_then(|pipe| peer_addr(&pipe).map(|pid| (pipe, pid))) {
                Err(e)
                    if matches!(
                        e.kind(),
                        io::ErrorKind::BrokenPipe | io::ErrorKind::NotConnected
                    ) =>
                {
                    continue;
                }
                result => return result,
            }
        }
    }
}
