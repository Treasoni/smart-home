package home.lan;

import android.annotation.SuppressLint;
import android.net.Uri;
import android.net.http.SslError;
import android.webkit.CookieManager;
import android.webkit.PermissionRequest;
import android.webkit.SslErrorHandler;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebMessage;
import android.webkit.WebMessagePort;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

import java.io.ByteArrayInputStream;
import java.io.FilterInputStream;
import java.io.IOException;
import java.net.ProtocolException;
import java.util.HashMap;
import java.util.Map;

import okhttp3.Request;
import okhttp3.Response;

/** Only verified Home HTML, assets and API responses reach this document.
 * Returning null from interception would silently fall back to WebView networking. */
final class HomeWeb extends WebViewClient {
    private final HomeActivity owner;
    final WebView view;
    volatile Endpoint current;
    private Writes writes;
    private boolean loaded;
    private volatile boolean documentReady;

    @SuppressLint("SetJavaScriptEnabled")
    HomeWeb(HomeActivity activity) {
        owner = activity;
        view = new WebView(activity);
        WebSettings settings = view.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        settings.setCacheMode(WebSettings.LOAD_NO_CACHE);
        settings.setSupportMultipleWindows(false);
        settings.setUserAgentString(settings.getUserAgentString() + " SmartHomeLink/1 Android");
        CookieManager.getInstance().setAcceptCookie(false);
        view.setWebViewClient(this);
        view.setWebChromeClient(new WebChromeClient() {
            @Override public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> result, FileChooserParams params) {
                return owner.chooseFile(result, params);
            }
            @Override public void onPermissionRequest(PermissionRequest request) {
                Endpoint endpoint = current;
                if (endpoint != null && endpoint.home.origin.equals(request.getOrigin().toString())
                        && request.getResources().length == 1
                        && PermissionRequest.RESOURCE_VIDEO_CAPTURE.equals(request.getResources()[0])) {
                    owner.cameraForPage(request);
                } else request.deny();
            }
        });
    }

    void connect(Endpoint endpoint) {
        Endpoint old = current;
        current = endpoint;
        if (old != null && old != endpoint) old.close();
        if (!loaded) {
            documentReady = false;
            view.loadUrl(endpoint.home.origin + "/");
        } else {
            // Do not throw away a user's edits or reload an in-flight form.
            view.evaluateJavascript("window.dispatchEvent(new Event('online'))", null);
        }
    }

    void pauseRoute() {
        Endpoint old = current;
        current = null;
        if (old != null) {
            old.close();
            view.evaluateJavascript("window.dispatchEvent(new Event('offline'))", null);
        }
    }

    void destroy() {
        pauseRoute();
        if (writes != null) writes.close();
        view.stopLoading();
        view.destroy();
    }

    void failed(Endpoint endpoint, IOException error) {
        owner.runOnUiThread(() -> {
            if (current == endpoint) owner.recover(error);
        });
    }

    @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
        return current == null || !request.isForMainFrame()
            || !request.getUrl().toString().equals(current.home.origin + "/");
    }

    @Override public void onReceivedSslError(WebView view, SslErrorHandler handler, SslError error) {
        handler.cancel();
    }

    @Override public void onPageStarted(WebView view, String url, android.graphics.Bitmap bitmap) {
        loaded = false;
        if (writes != null) {
            writes.close();
            writes = null;
        }
    }

    @Override public void onPageFinished(WebView view, String url) {
        Endpoint endpoint = current;
        if (endpoint == null || !documentReady || loaded || !url.equals(endpoint.home.origin + "/")) return;
        WebMessagePort[] pair = view.createWebMessageChannel();
        writes = new Writes(this, pair[0]);
        view.postWebMessage(new WebMessage("home-lan-v1", new WebMessagePort[]{pair[1]}),
                            Uri.parse(endpoint.home.origin));
        loaded = true;
    }

    private static WebResourceResponse blocked() {
        return new WebResourceResponse("text/plain", "UTF-8", 503, "Unavailable",
                java.util.Collections.singletonMap("Cache-Control", "no-store"), new ByteArrayInputStream(new byte[0]));
    }

    @Override public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest resource) {
        Endpoint endpoint = current;
        String url = resource.getUrl().toString();
        if (endpoint == null || !endpoint.accepts(url) || !resource.getMethod().equals("GET")
                || resource.isForMainFrame() && !url.equals(endpoint.home.origin + "/")) return blocked();
        try {
            Request.Builder request = new Request.Builder().url(url);
            for (Map.Entry<String, String> header : resource.getRequestHeaders().entrySet()) {
                String name = header.getKey();
                if (name.equalsIgnoreCase("Range") || name.equalsIgnoreCase("Accept") ||
                        name.equalsIgnoreCase("Last-Event-ID")) request.header(name, header.getValue());
            }
            Response response = endpoint.client.newCall(request.build()).execute();
            if (response.code() < 200 || response.code() >= 300 && response.code() < 400
                    || endpoint != current || resource.isForMainFrame() && response.code() != 200) {
                response.close();
                if (resource.isForMainFrame()) failed(endpoint, new ProtocolException());
                return blocked();
            }
            if (resource.isForMainFrame()) documentReady = true;
            Map<String, String> headers = new HashMap<>();
            for (String name : response.headers().names()) {
                if (!name.equalsIgnoreCase("Set-Cookie") && !name.equalsIgnoreCase("Transfer-Encoding")
                        && !name.equalsIgnoreCase("Connection")) headers.put(name, response.header(name));
            }
            headers.put("Cache-Control", "no-store");
            String type = response.header("Content-Type", "application/octet-stream").split(";")[0].trim();
            String encoding = type.startsWith("text/") || type.contains("json") || type.contains("javascript")
                    ? "UTF-8" : null;
            return new WebResourceResponse(type, encoding, response.code(), "Home", headers,
                new FilterInputStream(response.body().byteStream()) {
                    @Override public void close() { response.close(); }
                });
        } catch (IOException error) {
            failed(endpoint, error);
            return blocked();
        }
    }
}
