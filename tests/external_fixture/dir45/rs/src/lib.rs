use ldap3::{LdapConn, Scope, SearchEntry};

pub fn login(uid: &str) -> ldap3::Result<()> {
    let mut ldap = LdapConn::new("ldap://dir.rs.example:389")?;
    ldap.simple_bind("cn=admin,dc=example", "fixture-rs-ldap-literal-pw")?.success()?;
    let _ = ldap.search("dc=example", Scope::Subtree, &format!("(uid={})", uid), vec!["cn"])?;
    Ok(())
}
