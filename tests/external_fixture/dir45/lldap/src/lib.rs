//! Inbound LDAP listener, not an outbound client.
pub struct LdapServer;

impl LdapServer {
    pub fn listen(addr: &str) {
        let _ = addr;
    }
}

pub fn run() {
    LdapServer::listen("0.0.0.0:3890");
}
