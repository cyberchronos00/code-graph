import org.xbill.DNS.Lookup;
import org.xbill.DNS.Type;
import org.snmp4j.CommunityTarget;
import org.snmp4j.smi.UdpAddress;
import com.timgroup.statsd.NonBlockingStatsDClient;
import io.opentelemetry.exporter.otlp.trace.OtlpGrpcSpanExporter;
import com.ghgande.j2mod.modbus.net.TCPMasterConnection;
import org.eclipse.milo.opcua.sdk.client.OpcUaClient;

public class Clients {
    public void dnsLookup() throws Exception {
        Lookup lookup = new Lookup("lookup.java.example", Type.A);
        lookup.run();
    }

    public void snmpGet() {
        CommunityTarget target = new CommunityTarget();
        target.setCommunity("fixture-java-snmp-community");
        target.setAddress(new UdpAddress("snmp.java.example/161"));
    }

    public void statsdMetric() {
        NonBlockingStatsDClient client = new NonBlockingStatsDClient("app", "statsd.java.example", 8125);
        client.incrementCounter("orders.created");
    }

    public void otlpExport() {
        OtlpGrpcSpanExporter.builder().setEndpoint("http://otel.java.example:4317").build();
    }

    public void modbusRead() throws Exception {
        TCPMasterConnection conn = new TCPMasterConnection(java.net.InetAddress.getByName("modbus.java.example"));
        conn.setPort(502);
        conn.connect();
    }

    public void opcuaRead() throws Exception {
        OpcUaClient.create("opc.tcp://opcua.java.example:4840");
    }
}
