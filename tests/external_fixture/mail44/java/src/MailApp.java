import jakarta.mail.Session;
import jakarta.mail.Store;
import java.util.Properties;

public class MailApp {
    public static Session smtpImplicit() {
        Properties p = new Properties();
        p.put("mail.smtp.host", "smtp.jakarta.example");
        p.put("mail.smtp.port", "465");
        p.put("mail.smtp.ssl.enable", "true");
        p.put("mail.smtp.password", "fixture-java-literal-pw");
        return Session.getInstance(p);
    }

    public static Session smtpStarttls() {
        Properties p = new Properties();
        p.put("mail.smtp.host", "smtp.starttls.jakarta.example");
        p.put("mail.smtp.port", "587");
        p.put("mail.smtp.starttls.enable", "true");
        return Session.getInstance(p);
    }

    public static Store imap(Session session) throws Exception {
        Properties p = session.getProperties();
        p.put("mail.imaps.host", "imap.jakarta.example");
        Store store = session.getStore("imaps");
        store.connect("imap.jakarta.example", "shop", System.getenv("IMAP_PASSWORD"));
        return store;
    }

    public static Store pop(Session session) throws Exception {
        Store store = session.getStore("pop3s");
        store.connect("pop.jakarta.example", "shop", System.getenv("POP3_PASSWORD"));
        return store;
    }
}
