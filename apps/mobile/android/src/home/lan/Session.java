package home.lan;

import android.content.SharedPreferences;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;

import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.KeyStore;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;

import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

import okhttp3.Cookie;
import okhttp3.CookieJar;
import okhttp3.HttpUrl;

/** Only the hub's host-only login cookie is retained. The server still enforces
 * its normal lifetime and revocation. The web form never receives the session cookie. */
final class Session implements CookieJar {
    private static final String ALIAS = "home-lan-cookie-v1";
    private final Identity identity;
    private final SharedPreferences prefs;
    private Cookie current;
    private boolean forgotten;

    Session(Identity identity, SharedPreferences prefs) {
        this.identity = identity;
        this.prefs = prefs;
        String saved = prefs.getString("session", null);
        if (saved == null) return;
        try {
            byte[] payload = Base64.decode(saved, Base64.NO_WRAP);
            Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
            cipher.init(Cipher.DECRYPT_MODE, key(), new GCMParameterSpec(128, payload, 0, 12));
            cipher.updateAAD(identity.link.getBytes(StandardCharsets.US_ASCII));
            String text = new String(cipher.doFinal(payload, 12, payload.length - 12), StandardCharsets.UTF_8);
            Cookie cookie = Cookie.parse(HttpUrl.get(identity.origin + "/"), text);
            if (valid(cookie) && cookie.expiresAt() > System.currentTimeMillis()) current = cookie;
        } catch (Exception ignored) {
            prefs.edit().remove("session").apply();
        }
    }

    private static SecretKey key() throws Exception {
        KeyStore store = KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
        if (store.containsAlias(ALIAS)) return (SecretKey) store.getKey(ALIAS, null);
        KeyGenerator generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore");
        generator.init(new KeyGenParameterSpec.Builder(ALIAS,
            KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build());
        return generator.generateKey();
    }

    private boolean valid(Cookie c) {
        return c != null && c.secure() && c.httpOnly() && c.hostOnly()
            && c.name().equals("smart_home_session") && c.domain().equals(identity.host)
            && (c.path().equals("/") || c.path().equals("/api"));
    }

    @Override public synchronized void saveFromResponse(HttpUrl url, List<Cookie> cookies) {
        if (forgotten || !url.isHttps() || !identity.host.equals(url.host()) || url.port() != 8443) return;
        for (Cookie cookie : cookies) {
            if (!valid(cookie)) continue;
            current = cookie.expiresAt() > System.currentTimeMillis() ? cookie : null;
            SharedPreferences.Editor edit = prefs.edit().remove("session");
            if (current != null && current.persistent()) {
                try {
                    Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
                    cipher.init(Cipher.ENCRYPT_MODE, key());
                    cipher.updateAAD(identity.link.getBytes(StandardCharsets.US_ASCII));
                    byte[] bytes = cipher.doFinal(current.toString().getBytes(StandardCharsets.UTF_8));
                    byte[] nonce = cipher.getIV();
                    if (nonce.length != 12) throw new GeneralSecurityException();
                    byte[] payload = Arrays.copyOf(nonce, 12 + bytes.length);
                    System.arraycopy(bytes, 0, payload, 12, bytes.length);
                    edit.putString("session", Base64.encodeToString(payload, Base64.NO_WRAP));
                } catch (Exception ignored) {
                    // A locked or unavailable device keystore gives a memory-only session.
                }
            }
            edit.apply();
        }
    }

    @Override public synchronized List<Cookie> loadForRequest(HttpUrl url) {
        if (forgotten || current == null || !current.matches(url) || url.port() != 8443
                || current.expiresAt() <= System.currentTimeMillis()) return Collections.emptyList();
        return Collections.singletonList(current);
    }

    synchronized void forget() {
        forgotten = true;
        current = null;
        prefs.edit().clear().apply();
    }
}
