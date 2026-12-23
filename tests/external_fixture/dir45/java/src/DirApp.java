import com.unboundid.ldap.sdk.LDAPConnection;
import com.unboundid.ldap.sdk.SearchScope;
import javax.naming.Context;
import javax.naming.directory.InitialDirContext;
import javax.naming.directory.SearchControls;
import java.util.Hashtable;
import org.tinyradius.util.RadiusClient;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

@RestController
public class DirApp {
    @PostMapping("/login")
    public String login(@RequestParam String user, @RequestParam String password) throws Exception {
        LDAPConnection conn = new LDAPConnection("dir.java.example", 389);
        conn.bind("cn=admin,dc=example", "fixture-java-ldap-literal-pw");
        conn.search("dc=example", SearchScope.SUB, "(uid=" + user + ")");
        return "ok";
    }

    @PostMapping("/login/tls")
    public String loginTls(@RequestParam String user) throws Exception {
        LDAPConnection conn = new LDAPConnection("dir.java.starttls.example", 389);
        conn.bind("cn=admin,dc=example", System.getenv("LDAP_BIND_PASSWORD"));
        conn.search("dc=example", SearchScope.SUB, "(uid=" + user + ")");
        return "ok";
    }

    @PostMapping("/login/jndi")
    public String loginJndi(@RequestParam String user) throws Exception {
        Hashtable<String, String> env = new Hashtable<>();
        env.put(Context.INITIAL_CONTEXT_FACTORY, "com.sun.jndi.ldap.LdapCtxFactory");
        env.put(Context.PROVIDER_URL, "ldap://dir.jndi.example:389");
        InitialDirContext ctx = new InitialDirContext(env);
        ctx.search("dc=example", "(uid=" + user + ")", new SearchControls());
        return "ok";
    }

    @PostMapping("/login/radius")
    public String loginRadius(@RequestParam String user, @RequestParam String password) throws Exception {
        RadiusClient rc = new RadiusClient("radius.java.example", "fixture-java-radius-literal-secret");
        rc.authenticate(user, password);
        RadiusClient envClient = new RadiusClient("radius.java.env.example", System.getenv("RADIUS_SECRET"));
        envClient.authenticate(user, password);
        return "ok";
    }
}
