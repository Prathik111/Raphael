pub(crate) fn write_credential(target: &str, key: &[u8]) -> Result<(), String> {
    use windows_sys::Win32::Security::Credentials::{
        CredWriteW, CREDENTIALW, CRED_PERSIST_LOCAL_MACHINE, CRED_TYPE_GENERIC,
    };

    let mut target: Vec<u16> = target.encode_utf16().chain(std::iter::once(0)).collect();
    let entry = CREDENTIALW {
        Type: CRED_TYPE_GENERIC,
        TargetName: target.as_mut_ptr(),
        CredentialBlobSize: key.len() as u32,
        CredentialBlob: key.as_ptr().cast_mut(),
        Persist: CRED_PERSIST_LOCAL_MACHINE,
        ..CREDENTIALW::default()
    };
    // CredWriteW reads the target and blob synchronously while both are alive.
    if unsafe { CredWriteW(&entry, 0) } == 0 {
        return Err("Windows Credential Manager could not save the Groq key.".into());
    }
    Ok(())
}

#[cfg(all(test, windows))]
mod tests {
    use super::*;
    use std::ptr;
    use windows_sys::Win32::Security::Credentials::{
        CredDeleteW, CredFree, CredReadW, CREDENTIALW, CRED_TYPE_GENERIC,
    };

    #[test]
    fn windows_credential_storage_round_trips_an_isolated_fixture() {
        let target = format!("Raphael:Groq:Test:{}", std::process::id());
        let value = b"fixture-groq-value";
        write_credential(&target, value).unwrap();
        let target: Vec<u16> = target.encode_utf16().chain(std::iter::once(0)).collect();
        let mut entry: *mut CREDENTIALW = ptr::null_mut();
        let read = unsafe { CredReadW(target.as_ptr(), CRED_TYPE_GENERIC, 0, &mut entry) };
        let deleted = unsafe { CredDeleteW(target.as_ptr(), CRED_TYPE_GENERIC, 0) };
        assert_ne!(read, 0);
        let stored = unsafe {
            let item = &*entry;
            let data =
                std::slice::from_raw_parts(item.CredentialBlob, item.CredentialBlobSize as usize);
            let matches = data == value;
            CredFree(entry.cast());
            matches
        };
        assert!(stored);
        assert_ne!(deleted, 0);
    }
}
