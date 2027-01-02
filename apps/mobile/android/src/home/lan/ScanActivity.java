package home.lan;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.ImageFormat;
import android.hardware.camera2.CameraCaptureSession;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraDevice;
import android.hardware.camera2.CameraManager;
import android.hardware.camera2.CaptureRequest;
import android.media.Image;
import android.media.ImageReader;
import android.os.Bundle;
import android.os.Handler;
import android.os.HandlerThread;
import android.util.Size;
import android.view.Gravity;
import android.view.Surface;
import android.view.SurfaceHolder;
import android.view.SurfaceView;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.TextView;

import com.google.zxing.PlanarYUVLuminanceSource;
import java.nio.ByteBuffer;
import java.util.Arrays;
import java.util.Comparator;

/** Camera frames stay in memory and are discarded as soon as the card matches. */
public final class ScanActivity extends Activity {
    private final HandlerThread frames = new HandlerThread("Home QR");
    private Handler worker;
    private CameraDevice camera;
    private ImageReader reader;
    private SurfaceView preview;
    private int generation;
    private boolean visible, surface;
    private final int match = FrameLayout.LayoutParams.MATCH_PARENT;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        frames.start();
        worker = new Handler(frames.getLooper());
        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.BLACK);
        preview = new SurfaceView(this);
        root.addView(preview, new FrameLayout.LayoutParams(match, match, Gravity.CENTER));
        TextView prompt = new TextView(this);
        prompt.setText("将 Home 连接卡对准画面中央");
        prompt.setGravity(Gravity.CENTER);
        prompt.setTextColor(Color.WHITE);
        prompt.setTextSize(18);
        prompt.setPadding(24, 120, 24, 48);
        prompt.setBackgroundColor(0x99000000);
        root.addView(prompt, new FrameLayout.LayoutParams(match, -2, Gravity.TOP));
        Button cancel = new Button(this);
        cancel.setText("取消扫描");
        cancel.setOnClickListener(v -> finish());
        FrameLayout.LayoutParams bottom = new FrameLayout.LayoutParams(-2, -2, Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL);
        bottom.bottomMargin = (int) (64 * getResources().getDisplayMetrics().density);
        root.addView(cancel, bottom);
        preview.getHolder().addCallback(new SurfaceHolder.Callback() {
            @Override public void surfaceCreated(SurfaceHolder holder) { surface = true; open(); }
            @Override public void surfaceChanged(SurfaceHolder holder, int type, int w, int h) {}
            @Override public void surfaceDestroyed(SurfaceHolder holder) { surface = false; release(); }
        });
        setContentView(root);
    }

    @Override public void onResume() { super.onResume(); visible = true; open(); }
    @Override public void onPause() { visible = false; release(); super.onPause(); }
    @Override public void onDestroy() { frames.quitSafely(); super.onDestroy(); }

    private void release() {
        generation++;
        if (camera != null) camera.close();
        if (reader != null) reader.close();
        camera = null;
        reader = null;
    }

    private void fail(int epoch) {
        if (epoch == generation) {
            setResult(RESULT_FIRST_USER);
            finish();
        }
    }

    @SuppressLint("MissingPermission")
    private void open() {
        if (!visible || !surface || reader != null) return;
        int epoch = ++generation;
        CameraManager manager = getSystemService(CameraManager.class);
        try {
            String id = manager.getCameraIdList()[0];
            for (String candidate : manager.getCameraIdList()) {
                if (Integer.valueOf(CameraCharacteristics.LENS_FACING_BACK).equals(
                        manager.getCameraCharacteristics(candidate).get(CameraCharacteristics.LENS_FACING))) {
                    id = candidate;
                    break;
                }
            }
            var map = manager.getCameraCharacteristics(id).get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP);
            var surfaces = Arrays.asList(map.getOutputSizes(SurfaceHolder.class));
            Size size = Arrays.stream(map.getOutputSizes(ImageFormat.YUV_420_888))
                .filter(s -> surfaces.contains(s) && s.getWidth() <= 1280)
                .max(Comparator.comparingInt(Size::getWidth)).orElseThrow(IllegalStateException::new);
            preview.getHolder().setFixedSize(size.getWidth(), size.getHeight());
            FrameLayout root = (FrameLayout) preview.getParent();
            boolean tall = root.getHeight() > root.getWidth();
            float ratio = tall ? (float) size.getHeight() / size.getWidth() : (float) size.getWidth() / size.getHeight();
            int width = Math.min(root.getWidth(), (int) (ratio * root.getHeight()));
            if (width > 0) preview.setLayoutParams(new FrameLayout.LayoutParams(width, (int)(width / ratio), Gravity.CENTER));
            ImageReader images = ImageReader.newInstance(size.getWidth(), size.getHeight(), ImageFormat.YUV_420_888, 2);
            reader = images;
            images.setOnImageAvailableListener(r -> decode(r, epoch), worker);
            manager.openCamera(id, new CameraDevice.StateCallback() {
                @Override public void onDisconnected(CameraDevice device) { device.close(); fail(epoch); }
                @Override public void onError(CameraDevice device, int error) { device.close(); fail(epoch); }
                @Override public void onOpened(CameraDevice device) {
                    if (epoch != generation) { device.close(); return; }
                    camera = device;
                    try {
                        Surface display = preview.getHolder().getSurface();
                        CaptureRequest.Builder request = device.createCaptureRequest(CameraDevice.TEMPLATE_PREVIEW);
                        request.addTarget(display);
                        request.addTarget(images.getSurface());
                        device.createCaptureSession(Arrays.asList(display, images.getSurface()),
                            new CameraCaptureSession.StateCallback() {
                                @Override public void onConfigureFailed(CameraCaptureSession session) { fail(epoch); }
                                @Override public void onConfigured(CameraCaptureSession session) {
                                    if (epoch != generation) { session.close(); return; }
                                    try { session.setRepeatingRequest(request.build(), null, worker); }
                                    catch (Exception e) { fail(epoch); }
                                }
                            }, null);
                    } catch (Exception e) { fail(epoch); }
                }
            }, null);
        } catch (Exception e) { fail(epoch); }
    }

    private void decode(ImageReader images, int epoch) {
        try (Image frame = images.acquireLatestImage()) {
            if (frame == null) return;
            Image.Plane y = frame.getPlanes()[0];
            ByteBuffer buffer = y.getBuffer();
            int w = frame.getWidth(), h = frame.getHeight();
            byte[] gray = new byte[w * h];
            for (int row = 0; row < h; row++) {
                buffer.position(row * y.getRowStride());
                buffer.get(gray, row * w, w);
            }
            Identity card = Codes.read(new PlanarYUVLuminanceSource(gray, w, h, 0, 0, w, h, false));
            if (card != null) runOnUiThread(() -> {
                if (generation != epoch) return;
                release();
                setResult(RESULT_OK, new Intent().putExtra("card", card.link));
                finish();
            });
        } catch (RuntimeException closed) { /* The preview was released. */ }
    }
}
