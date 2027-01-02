package home.lan;

import android.content.SharedPreferences;
import android.net.Network;
import android.os.Handler;
import android.os.Looper;

import java.io.IOException;
import java.net.InetAddress;
import java.security.GeneralSecurityException;
import java.util.HashSet;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

import javax.net.ssl.SSLException;

/** Verify a new route before switching. A stale probe cannot revive a forgotten
 * phone, replace a newer connection or send the previous user's commands. */
final class Route implements Finder.Listener {
    private final HomeActivity owner;
    private final Identity home;
    private final SharedPreferences prefs;
    private final Finder finder;
    private final Session session;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService probes = Executors.newFixedThreadPool(2);
    private final Set<InetAddress> testing = new HashSet<>();
    private Network network;
    private int generation;
    private boolean running, mismatch, connected;
    private InetAddress manual;
    private final Runnable tick = this::tick;

    Route(HomeActivity owner, Identity home, SharedPreferences prefs) {
        this.owner = owner;
        this.home = home;
        this.prefs = prefs;
        finder = new Finder(owner, home, this);
        session = new Session(home, prefs);
    }

    void start() {
        if (running) return;
        running = true;
        finder.start();
    }

    void stop() {
        running = false;
        generation++;
        finder.stop();
        testing.clear();
        main.removeCallbacks(tick);
        network = null;
        connected = false;
        owner.disconnected();
    }

    void close(boolean forget) {
        stop();
        if (forget) session.forget();
        probes.shutdownNow();
    }

    @Override public void changed(Network next) {
        network = next;
        mismatch = false;
        generation++;
        testing.clear();
        connected = false;
        owner.disconnected();
        if (network == null) {
            owner.status("请连接家庭 Wi-Fi", "请确认手机和中枢在同一个家庭网络。");
            return;
        }
        owner.status("正在寻找中枢", "找到后会自动核对连接卡，无需安装证书。");
        probeKnown();
        schedule(6000);
    }

    void retry(InetAddress hint) {
        if (hint != null) manual = hint;
        if (network == null) {
            owner.status("请连接家庭 Wi-Fi", "网络恢复后会自动重试。");
            return;
        }
        if (!connected) owner.status("正在核对中枢", "只会连接与这张卡匹配的设备。");
        probeKnown();
        finder.search();
        schedule(6000);
    }

    private void probeKnown() {
        InetAddress last = Identity.address(prefs.getString("last", ""));
        if (manual != null) candidate(manual);
        if (last != null) candidate(last);
    }

    private void schedule(int ms) {
        main.removeCallbacks(tick);
        if (running) main.postDelayed(tick, ms);
    }

    private void tick() {
        if (!running || network == null) return;
        if (connected) {
            probeKnown();
        } else {
            if (!mismatch) owner.status("还没找到中枢", "请检查中枢电源和局域网发现。访客网络可能限制同一 Wi-Fi 下的设备互访。");
            probeKnown();
            finder.search();
        }
        schedule(connected ? 15000 : 9000);
    }

    @Override public void discoveryUnavailable() {
        if (!connected && !mismatch)
            owner.status("暂时无法搜索", "请允许访问本地网络，或输入当前 IP。手机仍会核对中枢身份。");
    }

    @Override public void candidate(InetAddress address) {
        Network lan = network;
        if (!running || lan == null || !Identity.privateIP(address) || testing.size() >= 4 || !testing.add(address)) return;
        int epoch = generation;
        probes.execute(() -> {
            Endpoint test = null;
            boolean ok = false, invalid = false;
            try {
                test = new Endpoint(home, address, lan.getSocketFactory(), session);
                ok = test.healthy();
            } catch (SSLException | GeneralSecurityException e) {
                invalid = true;
            } catch (IOException | RuntimeException ignored) {}
            Endpoint ready = test;
            boolean accepted = ok, rejected = invalid;
            main.post(() -> {
                if (generation == epoch && running) {
                    testing.remove(address);
                    if (accepted) {
                        generation++;
                        testing.clear();
                        mismatch = false;
                        manual = null;
                        String previous = prefs.getString("last", "");
                        prefs.edit().putString("last", address.getHostAddress()).apply();
                        boolean same = connected && address.getHostAddress().equals(previous);
                        connected = true;
                        if (same) ready.close();
                        else owner.connected(ready);
                        schedule(15000);
                        return;
                    }
                    if (!connected || address.getHostAddress().equals(prefs.getString("last", ""))) {
                        if (connected) recover(rejected);
                        else if (rejected) warn();
                    }
                }
                if (ready != null) ready.close();
            });
        });
    }

    private void warn() {
        mismatch = true;
        owner.status("无法核对中枢身份", "已停止连接这个地址。请检查时间和连接卡。若换过设备，请向管理员领取新卡。");
    }

    void recover(boolean certificate) {
        if (!running || !connected) return;
        connected = false;
        owner.disconnected();
        if (certificate) warn();
        else owner.status("正在重新连接", "网络已变化。恢复后请先检查设备状态，之前的操作不会重发。");
        probeKnown();
        finder.search();
        schedule(6000);
    }
}
