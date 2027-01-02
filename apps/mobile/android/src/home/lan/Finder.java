package home.lan;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.NetworkRequest;
import android.net.nsd.NsdManager;
import android.net.nsd.NsdServiceInfo;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;

import java.net.InetAddress;
import java.util.LinkedHashSet;
import java.util.Set;

/** One interest, on the current local network only. Never enumerate a subnet. */
final class Finder {
    interface Listener {
        void changed(Network local);
        void candidate(InetAddress address);
        void discoveryUnavailable();
    }

    private final NsdManager nsd;
    private final ConnectivityManager connectivity;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final Identity home;
    private final Listener listener;
    private final Set<Network> networks = new LinkedHashSet<>();
    private final ConnectivityManager.NetworkCallback changes = new ConnectivityManager.NetworkCallback() {
        @Override public void onAvailable(Network network) {
            networks.add(network);
            update();
        }
        @Override public void onLost(Network network) {
            networks.remove(network);
            update();
        }
    };
    private Network local;
    private boolean running;
    private Browse browse;
    private Runnable stopWatching;

    Finder(Context context, Identity home, Listener listener) {
        this.home = home;
        this.listener = listener;
        nsd = context.getSystemService(NsdManager.class);
        connectivity = context.getSystemService(ConnectivityManager.class);
    }

    void start() {
        if (running) return;
        running = true;
        NetworkRequest request = new NetworkRequest.Builder()
            .addTransportType(NetworkCapabilities.TRANSPORT_WIFI)
            .addTransportType(NetworkCapabilities.TRANSPORT_ETHERNET).build();
        connectivity.registerNetworkCallback(request, changes, main);
        listener.changed(null);
    }

    private void update() {
        if (!running || local != null && networks.contains(local)) return;
        stopBrowse();
        local = networks.isEmpty() ? null : networks.iterator().next();
        listener.changed(local);
        if (local != null) search();
    }

    void search() {
        if (local == null || !running) return;
        stopBrowse();
        browse = new Browse();
        try {
            if (Build.VERSION.SDK_INT >= 33) {
                nsd.discoverServices(Identity.SERVICE, NsdManager.PROTOCOL_DNS_SD, local, main::post, browse);
            } else nsd.discoverServices(Identity.SERVICE, NsdManager.PROTOCOL_DNS_SD, browse);
        } catch (RuntimeException unavailable) {
            browse = null;
            listener.discoveryUnavailable();
        }
    }

    private void stopBrowse() {
        if (stopWatching != null) {
            stopWatching.run();
            stopWatching = null;
        }
        if (browse != null) {
            try { nsd.stopServiceDiscovery(browse); } catch (RuntimeException ignored) {}
            browse = null;
        }
    }

    void stop() {
        if (!running) return;
        running = false;
        stopBrowse();
        connectivity.unregisterNetworkCallback(changes);
        networks.clear();
        local = null;
    }

    private final class Browse implements NsdManager.DiscoveryListener {
        private boolean ours(NsdServiceInfo info) {
            return browse == this && home.instance.equals(info.getServiceName());
        }
        private void resolved(NsdServiceInfo info) {
            if (!ours(info) || info.getPort() != 8443) return;
            if (Build.VERSION.SDK_INT >= 34) {
                for (InetAddress ip : info.getHostAddresses()) if (Identity.privateIP(ip)) listener.candidate(ip);
            } else if (Identity.privateIP(info.getHost())) listener.candidate(info.getHost());
        }

        @Override public void onServiceFound(NsdServiceInfo info) {
            main.post(() -> {
                if (!ours(info) || stopWatching != null) return;
                try {
                    if (Build.VERSION.SDK_INT >= 34) watch(info);
                    else nsd.resolveService(info, new NsdManager.ResolveListener() {
                        @Override public void onServiceResolved(NsdServiceInfo found) { main.post(() -> resolved(found)); }
                        @Override public void onResolveFailed(NsdServiceInfo info, int error) { }
                    });
                } catch (RuntimeException e) { listener.discoveryUnavailable(); }
            });
        }

        // Available from Android 14. Follow updates to an existing service even
        // when only its A record changed and the PTR never disappeared.
        private void watch(NsdServiceInfo info) {
            NsdManager.ServiceInfoCallback watcher = new NsdManager.ServiceInfoCallback() {
                @Override public void onServiceUpdated(NsdServiceInfo found) { resolved(found); }
                @Override public void onServiceLost() { }
                @Override public void onServiceInfoCallbackUnregistered() { }
                @Override public void onServiceInfoCallbackRegistrationFailed(int error) {
                    if (browse == Browse.this) {
                        stopWatching = null;
                        listener.discoveryUnavailable();
                    }
                }
            };
            nsd.registerServiceInfoCallback(info, main::post, watcher);
            stopWatching = () -> {
                try { nsd.unregisterServiceInfoCallback(watcher); } catch (RuntimeException ignored) {}
            };
        }

        @Override public void onStartDiscoveryFailed(String type, int code) {
            main.post(() -> { if (browse == this) listener.discoveryUnavailable(); });
        }
        @Override public void onDiscoveryStarted(String type) {}
        @Override public void onDiscoveryStopped(String type) {}
        @Override public void onStopDiscoveryFailed(String type, int error) {}
        @Override public void onServiceLost(NsdServiceInfo info) {}
    }
}
