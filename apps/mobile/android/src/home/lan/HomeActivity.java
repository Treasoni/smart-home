package home.lan;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.text.InputFilter;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.WindowInsets;
import android.webkit.PermissionRequest;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebStorage;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import java.io.IOException;
import java.net.InetAddress;
import javax.net.ssl.SSLException;

public final class HomeActivity extends Activity {
    private static final int CAMERA = 1, LAN = 2, SCAN = 3, IMAGE = 4, FILE = 5, OWNER_CARD = 6;
    private static final int INK = 0xff262521, SECONDARY = 0xff65635b, ACCENT = 0xffa54b23, BG = 0xfff8f7f3;
    private SharedPreferences prefs;
    private Identity home;
    private Route route;
    private HomeWeb web;
    private LinearLayout root;
    private TextView heading, detail, badge, feedback;
    private boolean active;
    private PermissionRequest camera;
    private ValueCallback<Uri[]> file;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        prefs = getSharedPreferences("lan-v1", MODE_PRIVATE);
        root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(BG);
        if (Build.VERSION.SDK_INT >= 30) {
            root.setOnApplyWindowInsetsListener((v, insets) -> {
                var safe = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout() |
                        WindowInsets.Type.ime());
                v.setPadding(safe.left, safe.top, safe.right, safe.bottom);
                return WindowInsets.CONSUMED;
            });
        }
        setContentView(root);
        home = Identity.parse(prefs.getString("link", ""));
        if (home == null) welcome();
        else prepare(false);
    }

    private int dp(int value) { return (int)(value * getResources().getDisplayMetrics().density + 0.5f); }

    private TextView label(String value, int size, int color, boolean bold) {
        TextView label = new TextView(this);
        label.setText(value);
        label.setTextSize(size);
        label.setTextColor(color);
        label.setLineSpacing(0, 1.18f);
        if (bold) label.setTypeface(Typeface.DEFAULT_BOLD);
        return label;
    }

    private Button button(String title, boolean primary, View.OnClickListener action) {
        Button button = new Button(this);
        button.setText(title);
        button.setAllCaps(false);
        button.setTextSize(16);
        button.setTextColor(primary ? 0xffffffff : ACCENT);
        button.setMinimumHeight(dp(52));
        button.setElevation(0);
        button.setStateListAnimator(null);
        GradientDrawable shape = new GradientDrawable();
        shape.setColor(primary ? ACCENT : 0xfff2e9df);
        shape.setCornerRadius(dp(15));
        button.setBackground(new android.graphics.drawable.RippleDrawable(
            android.content.res.ColorStateList.valueOf(0x28000000), shape, null));
        button.setOnClickListener(action);
        return button;
    }

    private void row(LinearLayout layout, View item, int space) {
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(-1, -2);
        params.topMargin = dp(space);
        layout.addView(item, params);
    }

    private LinearLayout screen(String title, String message) {
        root.removeAllViews();
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        LinearLayout column = new LinearLayout(this);
        column.setOrientation(LinearLayout.VERTICAL);
        column.setGravity(Gravity.CENTER_VERTICAL);
        int margin = Math.max(dp(26), (getResources().getDisplayMetrics().widthPixels - dp(430)) / 2);
        column.setPadding(margin, dp(28), margin, dp(28));
        ImageView icon = new ImageView(this);
        icon.setImageResource(R.drawable.home);
        icon.setClipToOutline(true);
        icon.setOutlineProvider(new android.view.ViewOutlineProvider() {
            @Override public void getOutline(View view, android.graphics.Outline outline) {
                outline.setRoundRect(0, 0, view.getWidth(), view.getHeight(), dp(16));
            }
        });
        column.addView(icon, dp(64), dp(64));
        heading = label(title, 28, INK, true);
        row(column, heading, 24);
        detail = label(message, 16, SECONDARY, false);
        row(column, detail, 10);
        scroll.addView(column);
        root.addView(scroll, -1, -1);
        return column;
    }

    private void welcome() {
        LinearLayout column = screen("连接我的家", "连接家里的 Wi-Fi，扫描盒子附带的 Home 连接卡。也可以让管理员在“我的账号 → 手机连接”中出示连接卡。");
        row(column, button("扫描连接卡", true, v -> scan()), 30);
        row(column, button("从图片读取", false, v -> startActivityForResult(
            new Intent(Intent.ACTION_OPEN_DOCUMENT).setType("image/*").addCategory(Intent.CATEGORY_OPENABLE), IMAGE)), 12);
        row(column, button("输入连接码", false, v -> input(false)), 12);
        feedback = label("连接卡只标识中枢。无需安装证书，连接后仍要登录。", 14, SECONDARY, false);
        feedback.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        row(column, feedback, 20);
    }

    private void scan() {
        if (checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED)
            startActivityForResult(new Intent(this, ScanActivity.class), SCAN);
        else requestPermissions(new String[]{Manifest.permission.CAMERA}, CAMERA);
    }

    private void input(boolean address) {
        EditText value = new EditText(this);
        value.setHint(address ? "例如 192.168.1.20" : "粘贴管理员提供的连接码");
        value.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        value.setMaxLines(5);
        value.setTextSize(15);
        value.setFilters(new InputFilter[]{new InputFilter.LengthFilter(address ? 32 : 512)});
        value.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO);
        FrameLayout container = new FrameLayout(this);
        container.setPadding(dp(20), dp(10), dp(20), 0);
        container.addView(value);
        AlertDialog dialog = new AlertDialog.Builder(this)
            .setTitle(address ? "输入中枢当前 IP" : "输入连接码")
            .setMessage(address ? "仅用于本次寻找中枢，仍会核对原连接卡。" : "请使用来自自己家中枢的连接码。认领码请在创建账号时使用。")
            .setView(container).setNegativeButton("取消", null).setPositiveButton("继续", null).show();
        dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v -> {
            String text = value.getText().toString().trim();
            if (address) {
                InetAddress ip = Identity.address(text);
                if (ip == null) { value.setError("请输入完整的家庭内网 IPv4 地址"); return; }
                dialog.dismiss();
                if (route != null) route.retry(ip);
            } else {
                Identity card = Identity.parse(text);
                if (card == null) { value.setError("连接码无效，请从手机连接页面重新复制"); return; }
                dialog.dismiss();
                confirm(card);
            }
        });
    }

    private void confirm(Identity card) {
        if (isFinishing() || isDestroyed() || home != null) return;
        if (card == null) {
            feedback.setText("未读到 Home 连接卡。请使用清晰的完整二维码，或输入连接码。");
            return;
        }
        new AlertDialog.Builder(this).setTitle("连接这台中枢？")
            .setMessage(card.host + "\n\n请确认连接卡来自自己的盒子或家庭管理员。不要使用陌生人发送的二维码。\n\n公钥指纹  "
                + card.pin.substring(0, 8) + " … " + card.pin.substring(56))
            .setNegativeButton("取消", null)
            .setPositiveButton("确认连接", (dialog, which) -> {
                prefs.edit().clear().putString("link", card.link).apply();
                home = card;
                prepare(true);
            }).show();
    }

    private boolean permission() {
        return Build.VERSION.SDK_INT < 37 || checkSelfPermission(Manifest.permission.ACCESS_LOCAL_NETWORK)
            == PackageManager.PERMISSION_GRANTED;
    }

    private void prepare(boolean ask) {
        LinearLayout column = screen("正在寻找中枢", "连接家里的 Wi-Fi 后会自动核对这台中枢。");
        row(column, label(home.host, 14, ACCENT, true), 12);
        if (permission()) {
            if (route == null) route = new Route(this, home, prefs);
            row(column, button("重新寻找", true, v -> route.retry(null)), 28);
            row(column, button("输入当前 IP", false, v -> input(true)), 12);
            if (active) route.start();
        } else {
            status("允许访问本地网络", "Home 需要在家里查找这台中枢。若系统不再弹出提示，请在应用权限中允许访问本地网络。");
            row(column, button("允许本地网络访问", true, v -> requestLan()), 28);
            row(column, button("打开应用设置", false, v -> startActivity(new Intent(
                android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:" + getPackageName())))), 12);
            if (ask) requestLan();
        }
        row(column, button("忘记这台中枢", false, v -> forget()), 12);
    }

    private void requestLan() {
        if (Build.VERSION.SDK_INT >= 37)
            requestPermissions(new String[]{Manifest.permission.ACCESS_LOCAL_NETWORK}, LAN);
    }

    void status(String title, String body) {
        if (badge != null) badge.setText(title);
        heading.setText(title);
        detail.setText(body);
    }

    void connected(Endpoint endpoint) {
        if (web == null) {
            web = new HomeWeb(this);
            root.removeAllViews();
            LinearLayout bar = new LinearLayout(this);
            bar.setGravity(Gravity.CENTER_VERTICAL);
            bar.setPadding(dp(16), 0, dp(6), 0);
            badge = label("", 13, ACCENT, true);
            badge.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
            bar.addView(badge, new LinearLayout.LayoutParams(0, -2, 1));
            Button settings = button("中枢连接", false, v -> options());
            settings.setTextSize(13);
            settings.setMinHeight(0);
            settings.setMinimumHeight(0);
            settings.setPadding(dp(12), 0, dp(12), 0);
            settings.setBackgroundResource(android.R.drawable.list_selector_background);
            bar.addView(settings, -2, dp(44));
            root.addView(bar, -1, dp(44));
            root.addView(web.view, new LinearLayout.LayoutParams(-1, 0, 1));
        }
        status("已连接家庭中枢", "无需安装证书");
        web.connect(endpoint);
    }

    private void options() {
        boolean online = web.current != null;
        String info = online ? "已验证中枢身份\n" + web.current.ip.getHostAddress() : detail.getText().toString();
        new AlertDialog.Builder(this).setTitle(home.host).setMessage(info)
            .setPositiveButton(online ? "完成" : "重新寻找", (d, i) -> { if (!online) route.retry(null); })
            .setNeutralButton("输入 IP", (d, i) -> input(true))
            .setNegativeButton("忘记中枢", (d, i) -> forget()).show();
    }

    void disconnected() { if (web != null) web.pauseRoute(); }
    void recover(IOException error) { if (route != null) route.recover(error instanceof SSLException); }

    private void forget() {
        new AlertDialog.Builder(this).setTitle("忘记这台中枢？")
            .setMessage("此手机会清除连接卡和登录信息。中枢里的账号、房间和设备会保留。")
            .setNegativeButton("取消", null).setPositiveButton("确认忘记", (d, i) -> {
                if (route != null) route.close(true);
                route = null;
                prefs.edit().clear().apply();
                if (web != null) {
                    root.removeAllViews();
                    web.view.clearCache(true);
                    web.destroy();
                    WebStorage.getInstance().deleteAllData();
                }
                home = null;
                web = null;
                badge = null;
                welcome();
            }).show();
    }

    void cameraForPage(PermissionRequest request) {
        if (camera != null) { request.deny(); return; }
        camera = request;
        if (checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
            new AlertDialog.Builder(this).setTitle("允许扫描认领卡？")
                .setMessage("只允许已连接的中枢在当前页面使用相机。")
                .setPositiveButton("允许", (d, i) -> grantCamera(true))
                .setNegativeButton("取消", (d, i) -> grantCamera(false))
                .setOnCancelListener(d -> grantCamera(false)).show();
        } else requestPermissions(new String[]{Manifest.permission.CAMERA}, OWNER_CARD);
    }

    private void grantCamera(boolean granted) {
        if (camera == null) return;
        if (granted && web != null) camera.grant(new String[]{PermissionRequest.RESOURCE_VIDEO_CAPTURE});
        else camera.deny();
        camera = null;
    }

    boolean chooseFile(ValueCallback<Uri[]> result, WebChromeClient.FileChooserParams params) {
        if (file != null) return false;
        file = result;
        startActivityForResult(new Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
            .setType("*/*").putExtra(Intent.EXTRA_ALLOW_MULTIPLE,
                params.getMode() == WebChromeClient.FileChooserParams.MODE_OPEN_MULTIPLE), FILE);
        return true;
    }

    @Override public void onRequestPermissionsResult(int request, String[] permissions, int[] grants) {
        super.onRequestPermissionsResult(request, permissions, grants);
        boolean granted = grants.length > 0 && grants[0] == PackageManager.PERMISSION_GRANTED;
        if (request == CAMERA) {
            if (granted) scan();
            else feedback.setText("相机未开启。可以从图片读取或输入连接码。");
        } else if (request == LAN && granted && home != null && route == null) prepare(false);
        else if (request == OWNER_CARD) grantCamera(granted);
    }

    @Override protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request == FILE && file != null) {
            file.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(result, data));
            file = null;
        } else if (result == RESULT_OK && data != null && home == null) {
            if (request == SCAN) confirm(Identity.parse(data.getStringExtra("card")));
            if (request == IMAGE) new Thread(() -> {
                Identity card = Codes.image(getContentResolver(), data.getData());
                runOnUiThread(() -> confirm(card));
            }).start();
        } else if (request == SCAN && result == RESULT_FIRST_USER && feedback != null) {
            feedback.setText("相机暂时不可用。请从图片读取或输入连接码。");
        }
    }

    @Override public void onStart() {
        super.onStart();
        active = true;
        if (home != null && route == null && permission()) prepare(false);
        if (route != null) route.start();
        if (web != null) web.view.onResume();
    }
    @Override public void onStop() {
        active = false;
        if (route != null) route.stop();
        if (web != null) web.view.onPause();
        super.onStop();
    }
    @Override public void onDestroy() {
        if (route != null) route.close(false);
        if (web != null) {
            root.removeAllViews();
            web.destroy();
        }
        super.onDestroy();
    }
}
