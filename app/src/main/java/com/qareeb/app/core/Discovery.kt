package com.qareeb.app.core

import android.content.Context
import android.net.nsd.NsdManager
import android.net.nsd.NsdServiceInfo
import android.net.wifi.WifiManager
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.net.InetSocketAddress
import java.util.ArrayDeque

data class Peer(
    val deviceId: String,
    val name: String,
    val host: String,
    val port: Int,
    val lastSeen: Long = System.currentTimeMillis()
)

/**
 * Finds other phones running Qareeb on the same network.
 *
 * Two channels feed the same peer list: mDNS (NsdManager) is the primary one, and a small UDP
 * broadcast beacon runs alongside it because mDNS is unreliable on some routers and on some
 * Android builds. Whichever answers first wins; the freshest sighting is what the UI shows.
 */
class Discovery(
    private val context: Context,
    private val selfId: () -> String,
    private val selfName: () -> String,
    private val selfPort: () -> Int,
    private val onPeer: (Peer) -> Unit,
    private val onPeerGone: (String) -> Unit
) {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val lock = Any()
    private val nsd: NsdManager? =
        context.applicationContext.getSystemService(Context.NSD_SERVICE) as? NsdManager
    private val serviceToDevice = HashMap<String, String>()
    private val resolveQueue = ArrayDeque<NsdServiceInfo>()
    private var resolving = false
    private var regListener: NsdManager.RegistrationListener? = null
    private var discListener: NsdManager.DiscoveryListener? = null
    private var multicastLock: WifiManager.MulticastLock? = null
    private var beaconSocket: DatagramSocket? = null

    /** Rises by one per beacon, for the whole life of this process. */
    private val sequence = BeaconSequence()
    private var beaconJob: Job? = null
    private var rescanJob: Job? = null
    private var running = false

    fun start() {
        if (running) return
        running = true
        acquireMulticastLock()
        registerService()
        discoverServices()
        startBeacon()
        rescanJob = scope.launch {
            while (isActive) {
                delay(20_000)
                restartDiscovery()
            }
        }
    }

    /**
     * NsdManager reports a device once, so discovery is restarted periodically to keep the
     * device list and its online dot current.
     */
    private fun restartDiscovery() {
        discListener?.let { listener ->
            try {
                nsd?.stopServiceDiscovery(listener)
            } catch (e: Exception) {
                // Already stopped.
            }
        }
        discListener = null
        discoverServices()
    }

    fun stop() {
        if (!running) return
        running = false
        rescanJob?.cancel()
        rescanJob = null
        beaconJob?.cancel()
        beaconJob = null
        beaconSocket?.close()
        beaconSocket = null
        discListener?.let { listener ->
            try {
                nsd?.stopServiceDiscovery(listener)
            } catch (e: Exception) {
                // The listener may already be gone; nothing to do.
            }
        }
        discListener = null
        regListener?.let { listener ->
            try {
                nsd?.unregisterService(listener)
            } catch (e: Exception) {
                // Already unregistered.
            }
        }
        regListener = null
        multicastLock?.let { if (it.isHeld) it.release() }
        multicastLock = null
    }

    private fun acquireMulticastLock() {
        try {
            val wifi = context.applicationContext
                .getSystemService(Context.WIFI_SERVICE) as? WifiManager ?: return
            val lock = wifi.createMulticastLock("qareeb-discovery")
            lock.setReferenceCounted(true)
            lock.acquire()
            multicastLock = lock
        } catch (e: Exception) {
            // Multicast lock is best effort.
        }
    }

    private fun registerService() {
        val manager = nsd ?: return
        if (selfPort() <= 0) return
        val info = NsdServiceInfo().apply {
            serviceName = "qareeb-${selfId().take(6)}"
            serviceType = Wire.SERVICE_TYPE
            port = selfPort()
            setAttribute("id", selfId())
            setAttribute("name", selfName())
        }
        val listener = object : NsdManager.RegistrationListener {
            override fun onServiceRegistered(serviceInfo: NsdServiceInfo) = Unit
            override fun onRegistrationFailed(serviceInfo: NsdServiceInfo, errorCode: Int) = Unit
            override fun onServiceUnregistered(serviceInfo: NsdServiceInfo) = Unit
            override fun onUnregistrationFailed(serviceInfo: NsdServiceInfo, errorCode: Int) = Unit
        }
        regListener = listener
        try {
            manager.registerService(info, NsdManager.PROTOCOL_DNS_SD, listener)
        } catch (e: Exception) {
            regListener = null
        }
    }

    private fun discoverServices() {
        val manager = nsd ?: return
        val listener = object : NsdManager.DiscoveryListener {
            override fun onDiscoveryStarted(serviceType: String) = Unit

            override fun onServiceFound(serviceInfo: NsdServiceInfo) {
                enqueueResolve(serviceInfo)
            }

            override fun onServiceLost(serviceInfo: NsdServiceInfo) {
                val id = synchronized(lock) { serviceToDevice.remove(serviceInfo.serviceName) }
                if (id != null) onPeerGone(id)
            }

            override fun onDiscoveryStopped(serviceType: String) = Unit
            override fun onStartDiscoveryFailed(serviceType: String, errorCode: Int) = Unit
            override fun onStopDiscoveryFailed(serviceType: String, errorCode: Int) = Unit
        }
        discListener = listener
        try {
            manager.discoverServices(Wire.SERVICE_TYPE, NsdManager.PROTOCOL_DNS_SD, listener)
        } catch (e: Exception) {
            discListener = null
        }
    }

    private fun enqueueResolve(info: NsdServiceInfo) {
        val queued = synchronized(lock) {
            if (resolveQueue.size > 24) {
                false
            } else {
                resolveQueue.addLast(info)
                true
            }
        }
        if (queued) drainResolve()
    }

    /** NsdManager only resolves one service at a time, so resolves are serialised here. */
    private fun drainResolve() {
        val next = synchronized(lock) {
            if (resolving) return
            val queued = resolveQueue.pollFirst() ?: return
            resolving = true
            queued
        }
        val manager = nsd ?: run {
            synchronized(lock) { resolving = false }
            return
        }
        val listener = object : NsdManager.ResolveListener {
            override fun onResolveFailed(serviceInfo: NsdServiceInfo, errorCode: Int) {
                synchronized(lock) { resolving = false }
                drainResolve()
            }

            override fun onServiceResolved(serviceInfo: NsdServiceInfo) {
                synchronized(lock) { resolving = false }
                handleResolved(serviceInfo)
                drainResolve()
            }
        }
        try {
            manager.resolveService(next, listener)
        } catch (e: Exception) {
            synchronized(lock) { resolving = false }
            drainResolve()
        }
    }

    @Suppress("DEPRECATION")
    private fun handleResolved(info: NsdServiceInfo) {
        val attributes = info.attributes ?: return
        val id = attributes["id"]?.toString(Charsets.UTF_8) ?: return
        if (id == selfId()) return
        val name = attributes["name"]?.toString(Charsets.UTF_8) ?: info.serviceName
        val host = info.host?.hostAddress ?: return
        val port = info.port
        if (port <= 0) return
        synchronized(lock) { serviceToDevice[info.serviceName] = id }
        onPeer(Peer(id, name, host, port))
    }

    private fun startBeacon() {
        beaconJob = scope.launch {
            val socket = try {
                DatagramSocket(null).apply {
                    reuseAddress = true
                    broadcast = true
                    bind(InetSocketAddress(Wire.BEACON_PORT))
                }
            } catch (e: Exception) {
                null
            }
            if (socket == null) return@launch
            beaconSocket = socket
            launch { receiveLoop(socket) }
            while (isActive) {
                // Every beacon carries the next number, so the other side can tell a lost
                // broadcast from a quiet phone, and can describe this device before it connects.
                val payload = JSONObject(
                    Beacon.payload(
                        seq = sequence.next(),
                        id = selfId(),
                        name = selfName(),
                        port = selfPort(),
                        app = Identity.appLabel(context)
                    )
                ).toString().toByteArray(Charsets.UTF_8)
                try {
                    socket.send(
                        DatagramPacket(
                            payload,
                            payload.size,
                            InetAddress.getByName("255.255.255.255"),
                            Wire.BEACON_PORT
                        )
                    )
                } catch (e: Exception) {
                    // A blocked broadcast is not fatal; mDNS still runs.
                }
                delay(3000)
            }
        }
    }

    private suspend fun receiveLoop(socket: DatagramSocket) {
        val buffer = ByteArray(1024)
        while (currentCoroutineContext().isActive) {
            val packet = DatagramPacket(buffer, buffer.size)
            try {
                socket.receive(packet)
            } catch (e: Exception) {
                return
            }
            val host = packet.address?.hostAddress ?: continue
            try {
                val json = JSONObject(String(packet.data, 0, packet.length, Charsets.UTF_8))
                val id = json.optString("id")
                val port = json.optInt("port", 0)
                if (id.isEmpty() || id == selfId() || port <= 0) continue
                onPeer(Peer(id, json.optString("name", id), host, port))
            } catch (e: Exception) {
                // Ignore foreign datagrams on this port.
            }
        }
    }
}
