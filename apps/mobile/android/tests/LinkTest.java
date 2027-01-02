package home.lan;

import java.io.InputStream;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.KeyStore;
import java.security.MessageDigest;
import java.security.cert.CertificateException;
import java.security.cert.X509Certificate;
import java.util.HexFormat;
import javax.net.SocketFactory;
import okhttp3.CookieJar;

/** JVM checks use throwaway keytool fixtures only. They neither open a socket nor require an emulator. */
public final class LinkTest {
    private static X509Certificate leaf(String host, String start, String usage) throws Exception {
        Path folder = Files.createTempDirectory("local-home-test");
        Path file = folder.resolve("tls.p12");
        try {
            Process command = new ProcessBuilder(
                "keytool", "-genkeypair", "-alias", "test", "-keystore", file.toString(), "-storetype", "PKCS12",
                "-storepass", "temporary", "-dname", "CN=Test", "-keyalg", "EC", "-groupname", "secp256r1",
                "-ext", "san=dns:" + host, "-ext", "eku=" + usage, "-startdate", start, "-validity", "30")
                .redirectErrorStream(true).start();
            String output = new String(command.getInputStream().readAllBytes());
            if (command.waitFor() != 0) throw new AssertionError(output);
            try (InputStream in = Files.newInputStream(file)) {
                KeyStore store = KeyStore.getInstance("PKCS12");
                store.load(in, "temporary".toCharArray());
                return (X509Certificate) store.getCertificate("test");
            }
        } finally {
            Files.deleteIfExists(file);
            Files.deleteIfExists(folder);
        }
    }

    static String link(X509Certificate cert, String host) throws Exception {
        byte[] digest = MessageDigest.getInstance("SHA-256").digest(cert.getPublicKey().getEncoded());
        return "smarthome-lan://pair/v1/" + host + "/" + HexFormat.of().formatHex(digest);
    }

    static void reject(Identity id, X509Certificate cert) {
        try {
            id.checkServerTrusted(new X509Certificate[]{cert}, "EC");
            throw new AssertionError("Accepted invalid peer");
        } catch (CertificateException expected) { }
    }

    public static void main(String[] args) throws Exception {
        String host = "smart-home-12ab34cd.local";
        var cert = leaf(host, "-1d", "serverAuth");
        var card = link(cert, host);
        Identity identity = Identity.parse(card);
        assert identity != null;
        assert identity.instance.equals("smart-home-12ab34cd");
        assert identity.origin.equals("https://" + host + ":8443");
        for (String text : new String[]{"HOME1:INVALID", "https://intranet/", card + "?redirect",
                card.replace(host, "192.168.1.20"), card.replace(host, host + ".invalid"),
                card.toUpperCase(), card.replace("v1", "v2"), card + "#", card.substring(1)}) {
            assert Identity.parse(text) == null;
        }
        for (String text : new String[]{"192.168.2.099", "172.32.0.1", "8.8.8.8", "127.0.0.1", "0.0.0.0", "::1",
                "10.1.1.256", "10.1.2", "169.254.2.3", "10.2.4.6:443", "intranet", "10.3.4.2/"}) {
            assert Identity.address(text) == null;
        }
        for (String text : new String[]{"10.0.0.9", "172.16.6.8", "172.31.7.8", "192.168.12.8"}) {
            assert Identity.address(text).getHostAddress().equals(text);
        }
        identity.checkServerTrusted(new X509Certificate[]{cert}, "EC");
        reject(identity, leaf(host, "-1d", "serverAuth"));
        reject(Identity.parse(link(cert, "smart-home-00000000.local")), cert);
        for (X509Certificate invalid : new X509Certificate[]{leaf(host, "-35d", "serverAuth"),
                leaf(host, "+5d", "serverAuth"), leaf(host, "-1d", "clientAuth")}) {
            reject(Identity.parse(link(invalid, host)), invalid);
        }
        Endpoint route = new Endpoint(identity, Identity.address("10.0.0.9"),
            SocketFactory.getDefault(), CookieJar.NO_COOKIES);
        assert !route.client.followRedirects() && !route.client.retryOnConnectionFailure();
        assert route.client.dns().lookup(host).get(0).equals(Identity.address("10.0.0.9"));
        assert route.accepts(identity.origin + "/api/auth/login");
        for (String url : new String[]{"http://" + host + ":8443/", "https://" + host + ":18622/",
                identity.origin + "@elsewhere.invalid/", identity.origin + ".example.com/", "javascript:alert(1)"}) {
            assert !route.accepts(url);
        }
        System.out.println("Android card, IP scope, DNS, TLS pin, server name, EKU, expiry and redirects passed");
    }
}
