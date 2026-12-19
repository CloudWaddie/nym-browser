use age::{scrypt, secrecy::SecretString};
use anyhow::{Context, Result, ensure};
use std::io::{self, Read, Write};
use zeroize::Zeroizing;

const WORK_FACTOR: u8 = 17;

fn seal(password: &str, code: &str) -> Result<String> {
    ensure!(password.trim().chars().count() >= 12);
    ensure!(!password.split_whitespace().eq(code.split_whitespace()));
    ensure!(code.split_whitespace().count() == 24);
    let mut recipient = scrypt::Recipient::new(SecretString::from(password.to_owned()));
    recipient.set_work_factor(WORK_FACTOR);
    Ok(age::encrypt_and_armor(&recipient, code.as_bytes())?)
}

fn unlock(password: &str, vault: &str) -> Result<Zeroizing<Vec<u8>>> {
    let mut identity = scrypt::Identity::new(SecretString::from(password.to_owned()));
    identity.set_max_work_factor(WORK_FACTOR);
    Ok(Zeroizing::new(age::decrypt(&identity, vault.as_bytes())?))
}

pub fn run(mode: &str) -> Result<()> {
    let mut input = Zeroizing::new(String::new());
    io::stdin().take(8193).read_to_string(&mut input)?;
    ensure!(input.len() <= 8192);
    let (password, data) = input.split_once('\n').context("invalid")?;
    match mode {
        "seal-login" => io::stdout().write_all(seal(password, data)?.as_bytes())?,
        "unlock-login" => io::stdout().write_all(&unlock(password, data)?)?,
        _ => anyhow::bail!("invalid"),
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn local_login_needs_a_separate_password() {
        let code = ["fixture"; 24].join(" ");
        assert!(seal("short", &code).is_err());
        assert!(seal(&code, &code).is_err());
        assert!(seal("dummy test password", "unfinished").is_err());
    }

    #[test]
    fn age_login_round_trip_and_rejection() {
        let code = ["fixture"; 24].join(" ");
        let password = "dummy test password 🦊";
        let vault = seal(password, &code).unwrap();
        assert!(!vault.contains("fixture") && !vault.contains(password));
        assert_ne!(vault, seal(password, &code).unwrap());
        assert_eq!(&**unlock(password, &vault).unwrap(), code.as_bytes());
        assert!(unlock("wrong password", &vault).is_err());
        let mut damaged = vault.into_bytes();
        let i = damaged.len() - 60;
        damaged[i] = if damaged[i] == b'A' { b'B' } else { b'A' };
        assert!(unlock(password, std::str::from_utf8(&damaged).unwrap()).is_err());
    }
}
