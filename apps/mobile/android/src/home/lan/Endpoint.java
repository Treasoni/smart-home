package home.lan;

import java.io.IOException;
import java.net.InetAddress;
import java.net.ProtocolException;
import java.net.Proxy;
import java.net.UnknownHostException;
import java.security.GeneralSecurityException;
import java.util.Collections;
import java.util.concurrent.Executor;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

import javax.net.SocketFactory;
import javax.net.ssl.SSLContext;
import javax.net.ssl.TrustManager;

import okhttp3.CookieJar;
import okhttp3.HttpUrl;
import okhttp3.OkHttpClient;
import okhttp3.Protocol;
import okhttp3.Request;
import okhttp3.Response;

/** Keep the URL, SNI and cookies on the same host when the physical route changes.
 * No redirects, proxy, alternate DNS or automatic retransmission of writes. */
final class Endpoint {
    // TLS close_notify may write to the network even for an idle pooled socket.
    static final Executor CLEANUP = Executors.newSingleThreadExecutor();
    final Identity home;
    final InetAddress ip;
    final OkHttpClient client;

    Endpoint(Identity home, InetAddress ip, SocketFactory sockets, CookieJar jar) throws GeneralSecurityException {
        if (!Identity.privateIP(ip)) throw new IllegalArgumentException();
        this.home = home;
        this.ip = ip;
        SSLContext tls = SSLContext.getInstance("TLS");
        tls.init(null, new TrustManager[]{home}, null);
        client = new OkHttpClient.Builder()
            .socketFactory(sockets)
            .sslSocketFactory(tls.getSocketFactory(), home)
            .protocols(Collections.singletonList(Protocol.HTTP_1_1))
            .proxy(Proxy.NO_PROXY)
            .dns(host -> {
                if (!home.host.equals(host)) throw new UnknownHostException();
                return Collections.singletonList(ip);
            })
            .cookieJar(jar)
            .connectTimeout(3, TimeUnit.SECONDS)
            .readTimeout(40, TimeUnit.SECONDS)
            .writeTimeout(45, TimeUnit.SECONDS)
            .followSslRedirects(false).followRedirects(false).retryOnConnectionFailure(false)
            .addNetworkInterceptor(chain -> {
                Response response = chain.proceed(chain.request());
                if (response.isRedirect()) {
                    response.close();
                    throw new ProtocolException("Unexpected redirect");
                }
                // Even with connection retries disabled, OkHttp may repeat 503 + Retry-After: 0.
                return response.code() == 503 ? response.newBuilder().removeHeader("Retry-After").build() : response;
            })
            .build();
    }

    boolean accepts(String url) {
        if (url == null || !url.startsWith(home.origin + "/")) return false;
        HttpUrl parsed = HttpUrl.parse(url);
        return parsed != null && parsed.isHttps() && home.host.equals(parsed.host()) && parsed.port() == 8443
                && parsed.username().isEmpty() && parsed.password().isEmpty();
    }

    boolean healthy() throws IOException {
        // No session cookie is needed to validate an address candidate.
        OkHttpClient probe = client.newBuilder().cookieJar(CookieJar.NO_COOKIES).callTimeout(5, TimeUnit.SECONDS).build();
        try (Response result = probe.newCall(new Request.Builder().url(home.origin + "/api/health").build()).execute()) {
            return result.code() == 200 && result.peekBody(128).string().replace(" ", "").equals("{\"status\":\"ok\"}");
        }
    }

    void close() {
        CLEANUP.execute(() -> {
            client.dispatcher().cancelAll();
            client.connectionPool().evictAll();
        });
    }
}
