package com.qareeb.app.ui

import android.app.Application
import android.net.Uri
import android.provider.OpenableColumns
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.qareeb.app.core.AudioCall
import com.qareeb.app.core.Discovery
import com.qareeb.app.core.Lan
import com.qareeb.app.core.LanEvent
import com.qareeb.app.core.FileDecision
import com.qareeb.app.core.FrameType
import com.qareeb.app.core.FtpServer
import com.qareeb.app.core.Peer
import com.qareeb.app.data.AppSettings
import com.qareeb.app.data.ChatItem
import com.qareeb.app.data.ChatStore
import com.qareeb.app.data.Profile
import com.qareeb.app.data.ProfileStore
import com.qareeb.app.data.SettingsStore
import com.qareeb.app.notify.Notifications
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import org.json.JSONObject
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import java.io.File
import java.net.Inet4Address
import java.net.NetworkInterface
import java.util.UUID

data class DeviceRow(
    val peer: Peer,
    val online: Boolean,
    val connected: Boolean,
    val rttMs: Long?
)

enum class CallState { Idle, Outgoing, Incoming, Active }

data class CallUi(
    val state: CallState = CallState.Idle,
    val peerId: String? = null,
    val peerName: String = "",
    val startedAt: Long = 0L,
    val muted: Boolean = false,
    val failed: Boolean = false
)

data class UiState(
    val profile: Profile? = null,
    val devices: List<DeviceRow> = emptyList(),
    val scanning: Boolean = true,
    val activePeerId: String? = null,
    val chats: Map<String, List<ChatItem>> = emptyMap(),
    val showDistanceInfo: Boolean = false,
    val notice: String? = null,
    val settings: AppSettings = AppSettings(),
    val call: CallUi = CallUi(),
    val showSettings: Boolean = false,
    val ftpRunning: Boolean = false,
    val ftpAddress: String = "",
    val tab: Tab = Tab.Home
)

class QareebViewModel(app: Application) : AndroidViewModel(app) {

    private val store = ProfileStore(app)
    private val settingsStore = SettingsStore(app)
    private val chatStore = ChatStore(app)
    private var settings: AppSettings = settingsStore.load()
    private var appVisible = false
    private var ftpServer: FtpServer? = null
    private var ftpIp: String = ""
    private var cachedIp: String = ""
    private var audioCall: AudioCall? = null
    private var invitedPort = 0
    val deviceId: String = store.deviceId

    private var profile: Profile? = store.load()

    private val lan = Lan(app, deviceId) { advertisedName() }

    private val peers = LinkedHashMap<String, Peer>()
    private val connectedPeers = mutableSetOf<String>()
    private val latencies = HashMap<String, Long>()

    private val discovery = Discovery(
        context = app,
        selfId = { deviceId },
        selfName = { advertisedName() },
        selfPort = { lan.port },
        onPeer = { peer ->
            peers[peer.deviceId] = peer
            publish()
        },
        onPeerGone = { goneId ->
            peers.remove(goneId)
            publish()
        }
    )

    private val _state = MutableStateFlow(
        UiState(profile = profile, settings = settings, chats = chatStore.loadAll())
    )
    val state: StateFlow<UiState> = _state.asStateFlow()

    init {
        if (settings.ftpEnabled) {
            viewModelScope.launch(Dispatchers.IO) { startFtpServer() }
        }
        lan.filePolicy = { _, _, size ->
            when {
                size > settings.maxFileSizeBytes -> FileDecision.Reject
                settings.autoAcceptFiles -> FileDecision.Accept
                else -> FileDecision.Ask
            }
        }
        viewModelScope.launch(Dispatchers.IO) {
            cachedIp = localIpAddress()
            lan.start()
            discovery.start()
        }
        viewModelScope.launch {
            lan.events.collect { event -> handle(event) }
        }
        viewModelScope.launch {
            while (isActive) {
                delay(3000)
                publish()
            }
        }
        viewModelScope.launch(Dispatchers.IO) {
            // Follow the network: a new address means the FTP server must be re-bound.
            while (isActive) {
                delay(10_000)
                val current = localIpAddress()
                cachedIp = current
                if (settings.ftpEnabled) {
                    if (current != ftpIp) {
                        stopFtpServer()
                        if (current.isNotEmpty()) startFtpServer()
                    }
                }
            }
        }
    }

    fun saveProfile(name: String, photoUri: Uri?) {
        val clean = name.trim()
        if (clean.isEmpty()) return
        viewModelScope.launch(Dispatchers.IO) {
            val photo = if (photoUri != null) copyPhoto(photoUri) else profile?.photoPath
            val updated = Profile(clean, photo)
            profile = updated
            store.save(updated)
            _state.value = _state.value.copy(profile = updated)
        }
    }

    fun refresh() {
        _state.value = _state.value.copy(scanning = true)
        viewModelScope.launch(Dispatchers.IO) {
            discovery.stop()
            delay(300)
            discovery.start()
            delay(1200)
            _state.value = _state.value.copy(scanning = false)
        }
    }

    fun openChat(peerId: String) {
        val peer = peers[peerId] ?: return
        _state.value = _state.value.copy(activePeerId = peerId)
        viewModelScope.launch(Dispatchers.IO) { lan.connect(peer) }
    }

    fun closeChat() {
        _state.value = _state.value.copy(activePeerId = null)
    }

    fun retryConnection() {
        val peerId = _state.value.activePeerId ?: return
        val peer = peers[peerId] ?: return
        viewModelScope.launch(Dispatchers.IO) { lan.connect(peer) }
    }

    fun sendText(text: String) {
        val peerId = _state.value.activePeerId ?: return
        val clean = text.trim()
        if (clean.isEmpty()) return
        val item = ChatItem(
            id = newId("m"),
            mine = true,
            ts = System.currentTimeMillis(),
            text = clean
        )
        addItem(peerId, item)
        if (!lan.sendText(peerId, clean)) markFailed(peerId, item.id)
    }

    fun sendAttachment(uri: Uri) {
        val peerId = _state.value.activePeerId ?: return
        viewModelScope.launch(Dispatchers.IO) {
            val app = getApplication<Application>()
            val resolver = app.contentResolver
            val name = displayName(uri) ?: "file"
            val mime = resolver.getType(uri) ?: "application/octet-stream"
            val dir = File(app.cacheDir, "outgoing").apply { mkdirs() }
            val local = File(dir, "${System.currentTimeMillis()}-$name")
            try {
                resolver.openInputStream(uri)?.use { input ->
                    local.outputStream().use { output -> input.copyTo(output) }
                } ?: return@launch
            } catch (e: Exception) {
                return@launch
            }
            val itemId = newId("f")
            addItem(
                peerId,
                ChatItem(
                    id = itemId,
                    mine = true,
                    ts = System.currentTimeMillis(),
                    fileName = name,
                    filePath = local.absolutePath,
                    mime = mime,
                    size = local.length(),
                    progress = 0f
                )
            )
            lan.sendFile(peerId, itemId, local, name, mime)
        }
    }

    fun startCall(peerId: String) {
        val peer = peers[peerId] ?: return
        val audio = AudioCall(peer.host)
        val port = audio.open()
        if (port == 0) {
            _state.value = _state.value.copy(call = CallUi(peerId = peerId, peerName = peer.name, failed = true))
            return
        }
        audioCall = audio
        val sent = lan.sendControl(peerId, FrameType.CALL_INVITE, JSONObject().put("port", port))
        if (!sent) {
            audio.stop()
            audioCall = null
            _state.value = _state.value.copy(call = CallUi(peerId = peerId, peerName = peer.name, failed = true))
            return
        }
        _state.value = _state.value.copy(
            call = CallUi(state = CallState.Outgoing, peerId = peerId, peerName = peer.name)
        )
    }

    fun acceptCall() {
        val current = _state.value.call
        val peerId = current.peerId ?: return
        val peer = peers[peerId] ?: return
        val audio = audioCall ?: AudioCall(peer.host).also { audioCall = it }
        val port = audio.open()
        lan.sendControl(peerId, FrameType.CALL_ACCEPT, JSONObject().put("port", port))
        val started = audio.begin(invitedPort)
        Notifications.cancel(getApplication<Application>(), peerId.hashCode() + 1)
        _state.value = _state.value.copy(
            call = CallUi(
                state = if (started) CallState.Active else CallState.Idle,
                peerId = peerId,
                peerName = peer.name,
                startedAt = System.currentTimeMillis(),
                failed = !started
            )
        )
        if (!started) {
            audio.stop()
            audioCall = null
        }
    }

    fun declineCall() {
        val peerId = _state.value.call.peerId ?: return
        lan.sendControl(peerId, FrameType.CALL_DECLINE)
        finishCall(peerId)
    }

    fun endCall() {
        val peerId = _state.value.call.peerId ?: return
        lan.sendControl(peerId, FrameType.CALL_END)
        finishCall(peerId)
    }

    fun toggleMute() {
        val audio = audioCall ?: return
        val muted = !_state.value.call.muted
        audio.setMuted(muted)
        _state.value = _state.value.copy(call = _state.value.call.copy(muted = muted))
    }

    private fun finishCall(peerId: String) {
        audioCall?.stop()
        audioCall = null
        invitedPort = 0
        Notifications.cancel(getApplication<Application>(), peerId.hashCode() + 1)
        _state.value = _state.value.copy(call = CallUi())
    }

    val downloadFolder: String
        get() = lan.receivedFolder

    val localIp: String
        get() = cachedIp

    fun selectTab(tab: Tab) {
        _state.value = _state.value.copy(tab = tab)
    }

    private fun advertisedName(): String {
        val name = profile?.name ?: "Qareeb"
        return if (settings.showNameToDevices) name else deviceId
    }

    val ftpUser: String = "qareeb"

    val ftpPin: String
        get() = settingsStore.ftpPin

    fun setFtpEnabled(enabled: Boolean) {
        updateSettings(settings.copy(ftpEnabled = enabled))
        viewModelScope.launch(Dispatchers.IO) {
            if (enabled) startFtpServer() else stopFtpServer()
        }
    }

    private fun startFtpServer() {
        if (ftpServer?.running == true) return
        val ip = localIpAddress()
        if (ip.isEmpty()) {
            _state.value = _state.value.copy(ftpRunning = false, ftpAddress = "")
            return
        }
        val server = FtpServer(
            rootDir = File(lan.receivedFolder),
            user = ftpUser,
            pass = settingsStore.ftpPin,
            localIp = ip,
            port = FtpServer.DEFAULT_PORT,
            requirePin = !settings.adminMode
        )
        val started = server.start()
        ftpServer = if (started) server else null
        ftpIp = ip
        _state.value = _state.value.copy(
            ftpRunning = started,
            ftpAddress = if (started) "ftp://$ip:${FtpServer.DEFAULT_PORT}" else ""
        )
    }

    private fun stopFtpServer() {
        ftpServer?.stop()
        ftpServer = null
        _state.value = _state.value.copy(ftpRunning = false)
    }

    private fun localIpAddress(): String {
        return try {
            NetworkInterface.getNetworkInterfaces().toList()
                .flatMap { it.inetAddresses.toList() }
                .firstOrNull { address ->
                    !address.isLoopbackAddress && address is Inet4Address && address.isSiteLocalAddress
                }
                ?.hostAddress ?: ""
        } catch (e: Exception) {
            ""
        }
    }

    fun acceptFile(peerId: String, itemId: String) {
        val chats = _state.value.chats.toMutableMap()
        val list = chats[peerId] ?: return
        val updated = list.map { item ->
            if (item.id == itemId) item.copy(pending = false) else item
        }
        chats[peerId] = updated
        _state.value = _state.value.copy(chats = chats)
        chatStore.save(peerId, updated)
    }

    fun declineFile(peerId: String, itemId: String) {
        val chats = _state.value.chats.toMutableMap()
        val list = chats[peerId] ?: return
        val target = list.firstOrNull { it.id == itemId } ?: return
        target.filePath?.let { path ->
            runCatching { File(path).delete() }
        }
        val updated = list.map { item ->
            if (item.id == itemId) {
                item.copy(pending = false, failed = true, filePath = null)
            } else {
                item
            }
        }
        chats[peerId] = updated
        _state.value = _state.value.copy(chats = chats)
        chatStore.save(peerId, updated)
    }

    fun openSettings() {
        _state.value = _state.value.copy(showSettings = true)
    }

    fun closeSettings() {
        _state.value = _state.value.copy(showSettings = false)
    }

    fun clearHistory() {
        chatStore.clear()
        _state.value = _state.value.copy(chats = emptyMap())
    }

    fun updateSettings(updated: AppSettings) {
        val ftpRuleChanged = updated.adminMode != settings.adminMode
        settings = updated
        settingsStore.save(updated)
        _state.value = _state.value.copy(settings = updated)
        if (ftpRuleChanged && settings.ftpEnabled) {
            viewModelScope.launch(Dispatchers.IO) {
                stopFtpServer()
                startFtpServer()
            }
        }
    }

    fun setAppVisible(visible: Boolean) {
        appVisible = visible
    }

    fun showDistanceInfo(show: Boolean) {
        _state.value = _state.value.copy(showDistanceInfo = show)
    }

    fun clearNotice() {
        _state.value = _state.value.copy(notice = null)
    }

    private fun handle(event: LanEvent) {
        when (event) {
            is LanEvent.Connected -> {
                connectedPeers.add(event.peerId)
                latencies[event.peerId] = event.rttMs
                publish()
            }

            is LanEvent.Disconnected -> {
                connectedPeers.remove(event.peerId)
                latencies.remove(event.peerId)
                publish()
            }

            is LanEvent.TextReceived -> {
                addItem(
                    event.peerId,
                    ChatItem(
                        id = newId("in"),
                        mine = false,
                        ts = event.ts,
                        text = event.text
                    )
                )
                val showingThisChat = appVisible && _state.value.activePeerId == event.peerId
                if (!showingThisChat) {
                    Notifications.message(
                        getApplication<Application>(),
                        event.peerId,
                        peers[event.peerId]?.name
                            ?: getApplication<Application>().getString(com.qareeb.app.R.string.app_name),
                        event.text,
                        enabled = settings.notificationsEnabled,
                        sound = settings.notificationSound,
                        vibrate = settings.notificationVibration
                    )
                }
            }

            is LanEvent.FileProgress -> updateProgress(
                event.peerId,
                event.transferId,
                event.transferred,
                event.total
            )

            is LanEvent.FileReceived -> addItem(
                event.peerId,
                ChatItem(
                    id = newId("r"),
                    mine = false,
                    ts = System.currentTimeMillis(),
                    fileName = event.name,
                    filePath = event.path,
                    mime = event.mime,
                    size = event.size,
                    pending = event.pending
                )
            )

            is LanEvent.FileSent -> finishProgress(event.peerId, event.transferId)

            is LanEvent.Failed -> markPendingFailed(event.peerId)

            is LanEvent.FileDeclined -> addItem(
                event.peerId,
                ChatItem(
                    id = newId("d"),
                    mine = false,
                    ts = System.currentTimeMillis(),
                    text = "ملف مرفوض: ${event.name}",
                    failed = true
                )
            )

            is LanEvent.FileRejected -> markFailed(event.peerId, event.transferId)

            is LanEvent.CallInvite -> {
                invitedPort = event.udpPort
                val name = peers[event.peerId]?.name ?: ""
                _state.value = _state.value.copy(
                    call = CallUi(state = CallState.Incoming, peerId = event.peerId, peerName = name)
                )
                Notifications.incomingCall(getApplication<Application>(), event.peerId, name)
            }

            is LanEvent.CallAccepted -> {
                if (_state.value.call.state == CallState.Outgoing) {
                    val started = audioCall?.begin(event.udpPort) == true
                    _state.value = _state.value.copy(
                        call = _state.value.call.copy(
                            state = if (started) CallState.Active else CallState.Idle,
                            startedAt = System.currentTimeMillis(),
                            failed = !started
                        )
                    )
                    if (!started) {
                        audioCall?.stop()
                        audioCall = null
                    }
                }
            }

            is LanEvent.CallDeclined -> finishCall(event.peerId)

            is LanEvent.CallEnded -> finishCall(event.peerId)
        }
    }

    private fun publish() {
        val now = System.currentTimeMillis()
        val rows = peers.values
            .map { peer ->
                val fresh = now - peer.lastSeen < 25_000
                val connected = connectedPeers.contains(peer.deviceId)
                DeviceRow(
                    peer = peer,
                    online = fresh || connected,
                    connected = connected,
                    rttMs = latencies[peer.deviceId]
                )
            }
            .sortedWith(compareByDescending<DeviceRow> { it.connected }.thenByDescending { it.online })
        _state.value = _state.value.copy(devices = rows)
    }

    private fun newId(prefix: String): String = prefix + UUID.randomUUID().toString().take(12)

    private fun addItem(peerId: String, item: ChatItem) {
        val chats = _state.value.chats.toMutableMap()
        val list = (chats[peerId] ?: emptyList()) + item
        chats[peerId] = list
        _state.value = _state.value.copy(chats = chats)
        if (!item.pending) chatStore.append(peerId, item)
    }

    private fun updateProgress(peerId: String, transferId: String, transferred: Long, total: Long) {
        val chats = _state.value.chats.toMutableMap()
        val list = chats[peerId] ?: return
        chats[peerId] = list.map { item ->
            if (item.id == transferId) {
                item.copy(progress = if (total > 0) (transferred.toFloat() / total.toFloat()) else null)
            } else {
                item
            }
        }
        _state.value = _state.value.copy(chats = chats)
    }

    private fun finishProgress(peerId: String, transferId: String) {
        val chats = _state.value.chats.toMutableMap()
        val list = chats[peerId] ?: return
        val updated = list.map { item ->
            if (item.id == transferId) item.copy(progress = null) else item
        }
        chats[peerId] = updated
        _state.value = _state.value.copy(chats = chats)
        chatStore.save(peerId, updated)
    }

    private fun markPendingFailed(peerId: String) {
        val chats = _state.value.chats.toMutableMap()
        val list = chats[peerId] ?: return
        val updated = list.map { item ->
            if (item.progress != null) item.copy(failed = true, progress = null) else item
        }
        chats[peerId] = updated
        _state.value = _state.value.copy(chats = chats, notice = "send_failed")
        chatStore.save(peerId, updated)
    }

    private fun markFailed(peerId: String, itemId: String) {
        val chats = _state.value.chats.toMutableMap()
        val list = chats[peerId] ?: return
        val updated = list.map { item ->
            if (item.id == itemId) item.copy(failed = true, progress = null) else item
        }
        chats[peerId] = updated
        _state.value = _state.value.copy(chats = chats, notice = "send_failed")
        chatStore.save(peerId, updated)
    }

    private fun displayName(uri: Uri): String? {
        val app = getApplication<Application>()
        return try {
            app.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)
                ?.use { cursor ->
                    if (cursor.moveToFirst()) cursor.getString(0) else null
                }
        } catch (e: Exception) {
            null
        }
    }

    private fun copyPhoto(uri: Uri): String? {
        val app = getApplication<Application>()
        return try {
            val dir = File(app.filesDir, "profile").apply { mkdirs() }
            val target = File(dir, "avatar.jpg")
            app.contentResolver.openInputStream(uri)?.use { input ->
                target.outputStream().use { output -> input.copyTo(output) }
            }
            target.absolutePath
        } catch (e: Exception) {
            profile?.photoPath
        }
    }

    override fun onCleared() {
        ftpServer?.stop()
        ftpServer = null
        audioCall?.stop()
        audioCall = null
        discovery.stop()
        lan.stop()
        super.onCleared()
    }
}
