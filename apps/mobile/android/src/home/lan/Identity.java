package home.lan;

import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.UnknownHostException;
import java.security.MessageDigest;
import java.security.cert.CertificateException;
import java.security.cert.X509Certificate;
import java.security.interfaces.ECPublicKey;
import java.util.Collection;
import java.util.List;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import javax.net.ssl.X509TrustManager;

/** A pairing is a public key and a stable name obtained from a physical card.
 * DNS-SD and manually entered addresses are hints only. */
final class Identity implements X509TrustManager {
    private static final Pattern CARD = Pattern.compile(
        "smarthome-lan://pair/v1/(smart-home-[0-9a-f]{8}\\.local)/([0-9a-f]{64})");
    static final String SERVICE = "_homehub._tcp.";
    final String link, host, pin, origin, instance;
    private final byte[] expected = new byte[32];

    static Identity parse(String text) {
        if (text == null || text.length() > 140) return null;
        Matcher m = CARD.matcher(text.trim());
        return m.matches() ? new Identity(m) : null;
    }

    private Identity(Matcher m) {
        link = m.group();
        host = m.group(1);
        pin = m.group(2);
        origin = "https://" + host + ":8443";
        instance = host.substring(0, host.indexOf('.'));
        for (int i = 0; i < expected.length; i++) {
            expected[i] = (byte) Integer.parseInt(pin.substring(2 * i, 2 * i + 2), 16);
        }
    }

    static InetAddress address(String input) {
        if (input == null || input.length() > 15) return null;
        String[] pieces = input.split("\\.", -1);
        if (pieces.length != 4) return null;
        byte[] data = new byte[4];
        for (int i = 0; i < 4; i++) {
            if (!pieces[i].matches("0|[1-9][0-9]{0,2}")) return null;
            int part = Integer.parseInt(pieces[i]);
            if (part > 255) return null;
            data[i] = (byte) part;
        }
        try {
            InetAddress ip = InetAddress.getByAddress(data);
            return privateIP(ip) ? ip : null;
        } catch (UnknownHostException impossible) {
            return null;
        }
    }

    static boolean privateIP(InetAddress ip) {
        return ip instanceof Inet4Address && ip.isSiteLocalAddress();
    }

    @Override public void checkServerTrusted(X509Certificate[] chain, String auth) throws CertificateException {
        if (chain == null || chain.length == 0) throw new CertificateException();
        X509Certificate leaf = chain[0];
        leaf.checkValidity();
        try {
            if (!(leaf.getPublicKey() instanceof ECPublicKey key) || key.getParams().getCurve().getField().getFieldSize() != 256
                    || !MessageDigest.isEqual(expected, MessageDigest.getInstance("SHA-256").digest(key.getEncoded()))
                    || leaf.getBasicConstraints() != -1
                    || leaf.getExtendedKeyUsage() == null || !leaf.getExtendedKeyUsage().contains("1.3.6.1.5.5.7.3.1")) {
                throw new CertificateException();
            }
            Collection<List<?>> names = leaf.getSubjectAlternativeNames();
            if (names != null) for (List<?> entry : names) {
                if (Integer.valueOf(2).equals(entry.get(0)) && host.equals(entry.get(1))) return;
            }
        } catch (java.security.NoSuchAlgorithmException | RuntimeException e) {
            throw new CertificateException(e);
        }
        throw new CertificateException();
    }

    @Override public void checkClientTrusted(X509Certificate[] chain, String auth) throws CertificateException {
        throw new CertificateException();
    }
    @Override public X509Certificate[] getAcceptedIssuers() { return new X509Certificate[0]; }
}
