package home.lan;

import android.os.Handler;
import android.os.Looper;
import android.util.Base64;
import android.webkit.WebMessage;
import android.webkit.WebMessagePort;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.Iterator;
import java.util.Map;
import java.util.concurrent.TimeUnit;

import okhttp3.Call;
import okhttp3.Callback;
import okhttp3.MediaType;
import okhttp3.Request;
import okhttp3.RequestBody;
import okhttp3.Response;

/** Body transport for the verified, top-level Home document only. No generic
 * socket, header forwarding, cross-origin fetch, or request queue on disconnect. */
final class Writes extends WebMessagePort.WebMessageCallback {
    private static final int MAX = 20 * 1024 * 1024;
    private final Map<Integer, Call> live = new HashMap<>();
    private final Handler main = new Handler(Looper.getMainLooper());
    private final WebMessagePort port;
    private final HomeWeb web;
    private ByteArrayOutputStream upload;
    private int uploading = -1;
    private int last = 0;
    private boolean closed;

    Writes(HomeWeb web, WebMessagePort port) {
        this.web = web;
        this.port = port;
        port.setWebMessageCallback(this);
    }

    private void clear(int id) {
        if (id == uploading) {
            upload = null;
            uploading = -1;
        }
    }

    @Override public void onMessage(WebMessagePort source, WebMessage message) {
        if (closed || source != port || message.getData() == null) return;
        int id = -1;
        try {
            JSONObject data = new JSONObject(message.getData());
            id = data.getInt("id");
            if (data.optBoolean("cancel")) {
                clear(id);
                Call pending = live.remove(id);
                if (pending != null) Endpoint.CLEANUP.execute(pending::cancel);
                return;
            }
            if (id <= last || live.size() >= 32) throw new IllegalArgumentException();
            if (data.has("chunk")) {
                if (upload == null) {
                    uploading = id;
                    upload = new ByteArrayOutputStream();
                }
                String chunk = data.getString("chunk");
                if (uploading != id || chunk.length() > 32768) throw new IllegalArgumentException();
                byte[] bytes = Base64.decode(chunk, Base64.NO_WRAP);
                if (upload.size() + bytes.length > MAX) throw new IllegalArgumentException();
                upload.write(bytes, 0, bytes.length);
                return;
            }
            last = id;
            Endpoint endpoint = web.current;
            if (endpoint == null) throw new IllegalStateException();
            send(endpoint, id, data);
            clear(id);
        } catch (JSONException | RuntimeException invalid) {
            clear(id);
            if (id > 0 && !live.containsKey(id)) reply(id, 0, "", null);
        }
    }

    private void send(Endpoint endpoint, int id, JSONObject data) throws JSONException {
        String method = data.getString("method");
        String path = data.getString("path");
        if (!method.matches("POST|PUT|PATCH|DELETE") || path.length() > 4096
                || !path.matches("[a-zA-Z0-9_-][^#\\\\]*")) throw new IllegalArgumentException();
        String url = endpoint.home.origin + "/api/" + path;
        Request.Builder builder = new Request.Builder().url(url)
            .header("Origin", endpoint.home.origin).header("X-Smart-Home", "1");
        String mime = null;
        JSONObject headers = data.getJSONObject("headers");
        for (Iterator<String> it = headers.keys(); it.hasNext();) {
            String key = it.next();
            switch (key) {
                case "content-type": mime = headers.getString(key); break;
                case "x-model-meta": case "x-texture-name": builder.header(key, headers.getString(key)); break;
                default: throw new IllegalArgumentException();
            }
        }
        byte[] bytes;
        if (data.getBoolean("binary")) {
            if (uploading != id || upload == null || !(path.equals("models") || path.equals("textures")))
                throw new IllegalArgumentException();
            bytes = upload.toByteArray();
        } else {
            bytes = data.optString("body", "").getBytes(StandardCharsets.UTF_8);
        }
        if (bytes.length > MAX) throw new IllegalArgumentException();
        RequestBody body = RequestBody.create(bytes, mime == null ? null : MediaType.get(mime));
        Request request = builder.method(method, body).build();
        if (!endpoint.accepts(url) || !request.url().encodedPath().startsWith("/api/"))
            throw new IllegalArgumentException();
        Call call = endpoint.client.newCall(request);
        call.timeout().timeout(65, TimeUnit.SECONDS);
        live.put(id, call);
        call.enqueue(new Callback() {
            @Override public void onFailure(Call call, IOException exception) {
                main.post(() -> {
                    if (live.remove(id) == call) {
                        reply(id, 0, "", null);
                        web.failed(endpoint, exception);
                    }
                });
            }
            @Override public void onResponse(Call call, Response response) {
                try (response) {
                    int status = response.code();
                    String code = response.header("X-Error-Code");
                    String text = response.body().string();
                    main.post(() -> {
                        if (live.remove(id) == call) reply(id, status, text, code);
                    });
                } catch (IOException e) {
                    onFailure(call, e);
                }
            }
        });
    }

    private void reply(int id, int status, String text, String code) {
        if (closed) return;
        try {
            JSONObject data = new JSONObject().put("id", id).put("status", status).put("body", text).put("code", code);
            port.postMessage(new WebMessage(data.toString()));
        } catch (IllegalStateException | JSONException ignored) { close(); }
    }

    void close() {
        closed = true;
        upload = null;
        for (Call call : live.values()) Endpoint.CLEANUP.execute(call::cancel);
        live.clear();
        port.close();
    }
}
