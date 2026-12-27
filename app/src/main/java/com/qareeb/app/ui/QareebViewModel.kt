package com.qareeb.app.ui

import android.app.Application
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.provider.OpenableColumns
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.qareeb.app.core.CallAudioRoute
import com.qareeb.app.core.Discovery
import com.qareeb.app.core.CallLog
import com.qareeb.app.core.Lan
import com.qareeb.app.core.LanEvent
import com.qareeb.app.core.FileDecision
import com.qareeb.app.core.FrameType
import com.qareeb.app.core.FtpServer
import com.qareeb.app.core.Peer
import com.qareeb.app.core.SharedFolder
import com.qareeb.app.core.SharedFolders
import com.qareeb.app.core.SharedStorage
import com.qareeb.app.core.FileStorage
import com.qareeb.app.core.TreeStorage
import com.qareeb.app.core.RtcState
import com.qareeb.app.core.TrustStore
import com.qareeb.app.core.TrustedDevice
import com.qareeb.app.core.WebRtcCall
import com.qareeb.app.core.defaultRouteFor
import com.qareeb.app.core.fingerprintOf
import com.qareeb.app.data.AppSettings
import com.qareeb.app.data.ChatItem
import com.qareeb.app.data.ChatStore
import com.qareeb.app.data.DevicePhoto
import com.qareeb.app.data.Profile
import com.qareeb.app.data.ProfileStore
import com.qareeb.app.data.SettingsStore
import com.qareeb.app.notify.Notifications
import com.qareeb.app.notify.Ringer
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import org.json.JSONObject
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.io.FileOutputStream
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

/** A call never runs longer than this, voice or video: ninety minutes, then the app ends it. */
const val CALL_MAX_SECONDS = 90 * 60

data class CallUi(
    val state: CallState = CallState.Idle,
    val peerId: String? = null,
    val peerName: String = "",
    val startedAt: Long = 0L,
    val muted: Boolean = false,
    val failed: Boolean = false,
    val video: Boolean = false,
    /** This phone's camera is sending. False on a voice call, true once he turns it on. */
    val videoEnabled: Boolean = false,
    val speaker: Boolean = false,
    val connected: Boolean = false,
    /** The other side never answered inside the thirty seconds. */
    val noAnswer: Boolean = false,
    /** The other device's picture on disk, when there is one to show. */
    val avatarPath: String? = null,
    /** How many cameras this phone has; with one, the flip button is disabled. */
    val cameras: Int = 1,
    /** The call was ended by the ninety-minute limit, not by the network. */
    val limitReached: Boolean = false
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
    val tab: Tab = Tab.Home,
    val wifiInfoOpen: Boolean = false,
    /** The on-device diagnostic that prints what the platform returns about the network name. */
    val ssidProbeOpen: Boolean = false,
    val trustedDevices: List<TrustedDevice> = emptyList(),
    val trustRequest: TrustRequest? = null,
    val sharedFolders: List<SharedFolder> = emptyList(),
    val sharedFoldersOpen: Boolean = false,
    /** The last thing the computer moved, shown while it happens. */
    val transferLine: String = ""
)

/** A device asking to be paired, waiting for one answer from the owner. */
data class TrustRequest(
    val peerId: String,
    val name: String,
    val fingerprint: String
)

private const val RING_TIMEOUT_MS = 30_000L

class QareebViewModel(app: Application) : AndroidViewModel(app) {

    private val store = ProfileStore(app)
    private val settingsStore = SettingsStore(app)
    private val trustStore = TrustStore(app)
    private val chatStore = ChatStore(app)
    private val sharedFolders = SharedFolders(app)
    private var settings: AppSettings = settingsStore.load()
    private var appVisible = false
    private var ftpServer: FtpServer? = null
    private var ftpIp: String = ""
    private var cachedIp: String = ""
    private var rtc: WebRtcCall? = null
    private var pendingSdp: Pair<String, String>? = null

    /** The one timer that ends an unanswered call, whichever side started it. */
    private var ringTimeout: Job? = null
    private var durationLimit: Job? = null

    /**
     * Texts typed while the link to that device was down, waiting for it to come back.
     *
     * A message used to be written into a socket that might already be dead: the write succeeded,
     * the bubble said sent, and nothing arrived. Now a message that cannot be handed to a live link
     * stays here and goes out the moment the link is up, and the bubble says so until it does.
     */
    private val outbox = LinkedHashMap<String, MutableList<String>>()
    private val mainHandler = Handler(Looper.getMainLooper())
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
        UiState(
            profile = profile,
            settings = settings,
            // Nothing is loaded when the owner turned saving off: the conversation starts empty
            // and ends when the app does.
            chats = if (settings.saveHistory) chatStore.loadAll() else emptyMap(),
            trustedDevices = trustStore.all(),
            sharedFolders = sharedFolders.load()
        )
    )
    val state: StateFlow<UiState> = _state.asStateFlow()

    init {
        if (settings.ftpEnabled) {
            viewModelScope.launch(Dispatchers.IO) { startFtpServer() }
        }
        lan.trustValidator = { deviceId, token -> trustStore.isTrusted(deviceId, token) }
        // A trusted device browses the same tree the FTP server serves: the folders the owner
        // shared, plus the folder this app receives into.
        lan.storageProvider = { buildStorage() }
        lan.trustRequester = { peerId, name ->
            // One pairing prompt, ever. After it is answered this device pulls with nothing shown.
            _state.value = _state.value.copy(
                trustRequest = TrustRequest(peerId, name, fingerprintOf(peerId))
            )
        }
        lan.filePolicy = { peerId, _, size ->
            when {
                size > settings.maxFileSizeBytes -> FileDecision.Reject
                settings.autoAcceptFiles -> FileDecision.Accept
                lan.isTrustedDevice(peerId) -> FileDecision.Accept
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

    fun saveProfile(name: String, photoUri: Uri?, cropped: android.graphics.Bitmap? = null) {
        val clean = name.trim()
        if (clean.isEmpty()) return
        viewModelScope.launch(Dispatchers.IO) {
            val photo = when {
                cropped != null -> saveCroppedPhoto(cropped)
                photoUri != null -> copyPhoto(photoUri)
                else -> profile?.photoPath
            }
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
            text = clean,
            pending = true
        )
        addItem(peerId, item)
        deliverText(peerId, item)
    }

    /** Hands one text to the link, or parks it in the outbox until the link exists. */
    private fun deliverText(peerId: String, item: ChatItem) {
        val body = item.text.orEmpty()
        val result = lan.sendText(peerId, body, item.id)
        if (result == Lan.SendResult.Sent) {
            markDelivered(peerId, item.id)
            CallLog.add("chat: text handed to the link for $peerId")
            return
        }
        val reason = when (result) {
            Lan.SendResult.NoSession -> "no_link"
            Lan.SendResult.LinkClosed -> "link_closed"
            Lan.SendResult.WriteFailed -> "write_failed"
            Lan.SendResult.Sent -> "no_link"
        }
        outbox.getOrPut(peerId) { mutableListOf() }.add(item.id)
        markWaiting(peerId, item.id, reason)
        CallLog.add("chat: text held for $peerId, reason=" + reason)
        // One attempt to build the link; if it works the outbox is flushed by the connect event.
        peers[peerId]?.let { peer ->
            viewModelScope.launch(Dispatchers.IO) { lan.connect(peer) }
        }
    }

    /** The bubble says it is waiting, and why, until the link takes it. */
    private fun markWaiting(peerId: String, itemId: String, reason: String) {
        val chats = _state.value.chats.toMutableMap()
        val list = chats[peerId] ?: return
        chats[peerId] = list.map { item ->
            if (item.id == itemId) item.copy(pending = true, error = reason) else item
        }
        _state.value = _state.value.copy(chats = chats)
    }

    /** Everything that was waiting for this device goes out now, in the order it was typed. */
    private fun flushOutbox(peerId: String) {
        val waiting = outbox[peerId] ?: return
        if (waiting.isEmpty()) return
        val items = _state.value.chats[peerId].orEmpty()
        val stillWaiting = mutableListOf<String>()
        for (id in waiting) {
            val item = items.firstOrNull { it.id == id }
            if (item == null) continue
            if (lan.sendText(peerId, item.text.orEmpty(), id) == Lan.SendResult.Sent) {
                markDelivered(peerId, id)
                CallLog.add("chat: waiting text delivered to $peerId")
            } else {
                stillWaiting += id
            }
        }
        if (stillWaiting.isEmpty()) outbox.remove(peerId) else outbox[peerId] = stillWaiting
    }

    /** The link carried it: the bubble stops saying it is waiting, and the history keeps it. */
    private fun markDelivered(peerId: String, itemId: String) {
        val chats = _state.value.chats.toMutableMap()
        val list = chats[peerId] ?: return
        val target = list.firstOrNull { it.id == itemId } ?: return
        val delivered = target.copy(pending = false, error = null)
        chats[peerId] = list.map { if (it.id == itemId) delivered else it }
        _state.value = _state.value.copy(chats = chats)
        persist(peerId, delivered)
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

    /** Voice call: WebRTC audio only. */
    fun startCall(peerId: String) = beginCall(peerId, video = false)

    /** Video call: WebRTC audio and video, camera on from the start. */
    fun startVideoCall(peerId: String) = beginCall(peerId, video = true)

    fun currentRtc(): WebRtcCall? = rtc

    private fun beginCall(peerId: String, video: Boolean) {
        if (_state.value.call.state != CallState.Idle) return
        CallLog.start(File(lan.receivedFolder), "outgoing call to $peerId video=$video")
        val peer = peers[peerId]
        val call = newEngine(peerId, video, inviter = true) ?: run {
            _state.value = _state.value.copy(
                call = CallUi(peerId = peerId, peerName = peer?.name ?: "", video = video, failed = true)
            )
            return
        }
        if (!call.prepare()) {
            call.release()
            _state.value = _state.value.copy(
                call = CallUi(peerId = peerId, peerName = peer?.name ?: "", video = video, failed = true)
            )
            return
        }
        rtc = call
        _state.value = _state.value.copy(
            call = CallUi(
                state = CallState.Outgoing,
                peerId = peerId,
                peerName = peer?.name ?: "",
                video = video,
                videoEnabled = video,
                speaker = defaultRouteFor(video) == CallAudioRoute.Speaker,
                avatarPath = DevicePhoto.cachedPath(getApplication(), peerId),
                cameras = call.cameraCount()
            )
        )
        viewModelScope.launch(Dispatchers.IO) {
            if (!lan.isConnected(peerId) && peer != null) lan.connect(peer)
            val invite = JSONObject().put("video", video)
            DevicePhoto.ownPayload(getApplication())?.let { invite.put("avatar", it) }
            val sent = lan.sendControl(peerId, FrameType.CALL_INVITE, invite)
            if (!sent) withContext(Dispatchers.Main) { failCall(peerId) }
        }
    }

    private fun newEngine(peerId: String, video: Boolean, inviter: Boolean): WebRtcCall? = try {
        WebRtcCall(
            context = getApplication<Application>(),
            peerId = peerId,
            video = video,
            inviter = inviter,
            signal = { type, payload -> lan.sendControl(peerId, type, payload) },
            onState = { state -> onRtcState(peerId, state) },
            onRemoteVideo = { onRemoteVideo(peerId) }
        )
    } catch (e: Exception) {
        null
    }

    /**
     * A call rings for thirty seconds and no longer.
     *
     * The sound loops for that long and then stops; what ends the call is this timer, not the
     * length of the file. The caller is told nobody answered, the callee gets a missed call, and
     * both sides stop ringing.
     */
    private fun startRingTimeout(peerId: String) {
        ringTimeout?.cancel()
        ringTimeout = viewModelScope.launch {
            delay(RING_TIMEOUT_MS)
            val current = _state.value.call
            if (current.peerId != peerId) return@launch
            when {
                current.state == CallState.Incoming -> {
                    Ringer.stop()
                    lan.sendControl(peerId, FrameType.CALL_DECLINE)
                    Notifications.cancel(getApplication(), peerId.hashCode() + 1)
                    Notifications.missedCall(getApplication(), peerId, current.peerName)
                    finishCall(peerId)
                }
                current.state == CallState.Outgoing && !current.connected -> {
                    Ringer.stop()
                    lan.sendControl(peerId, FrameType.CALL_END)
                    _state.value = _state.value.copy(
                        call = _state.value.call.copy(failed = true, noAnswer = true)
                    )
                }
            }
        }
    }

    /**
     * Ninety minutes and the call ends, on both phones, whatever the connection is doing.
     *
     * It is the same shape as the ring timer: one job, cancelled when the call ends for any other
     * reason. The other side is told with its own frame, so both screens say the same thing
     * instead of one of them reporting a dropped connection.
     */
    private fun startDurationLimit(peerId: String) {
        durationLimit?.cancel()
        durationLimit = viewModelScope.launch {
            delay(CALL_MAX_SECONDS * 1000L)
            val current = _state.value.call
            if (current.peerId != peerId || !current.connected) return@launch
            lan.sendControl(peerId, FrameType.CALL_LIMIT)
            endAtLimit(peerId)
        }
    }

    private fun stopDurationLimit() {
        durationLimit?.cancel()
        durationLimit = null
    }

    /** The call is over, but the screen keeps the reason instead of reporting a failure. */
    private fun endAtLimit(peerId: String) {
        val current = _state.value.call
        if (current.peerId != peerId) return
        CallLog.add("the call reached its ninety minute limit")
        stopRingTimeout()
        stopDurationLimit()
        Ringer.stop()
        Notifications.cancel(getApplication<Application>(), peerId.hashCode() + 1)
        val engine = rtc
        rtc = null
        _state.value = _state.value.copy(
            call = current.copy(
                connected = false,
                failed = false,
                noAnswer = false,
                limitReached = true
            )
        )
        mainHandler.postDelayed({ engine?.release() }, 500L)
    }

    private fun stopRingTimeout() {
        ringTimeout?.cancel()
        ringTimeout = null
    }

    fun acceptCall() {
        val current = _state.value.call
        val peerId = current.peerId ?: return
        CallLog.start(File(lan.receivedFolder), "answering $peerId video=${current.video}")
        val call = newEngine(peerId, current.video, inviter = false)
        if (call == null || !call.prepare()) {
            call?.release()
            lan.sendControl(peerId, FrameType.CALL_DECLINE)
            _state.value = _state.value.copy(call = current.copy(failed = true))
            return
        }
        rtc = call
        stopRingTimeout()
        Ringer.stop()
        lan.sendControl(peerId, FrameType.CALL_ACCEPT)
        Notifications.cancel(getApplication<Application>(), peerId.hashCode() + 1)
        _state.value = _state.value.copy(
            call = current.copy(state = CallState.Active, cameras = call.cameraCount())
        )
        // An offer that beat the answer is applied now instead of being dropped.
        pendingSdp?.let { (type, sdp) ->
            pendingSdp = null
            CallLog.add("applying the held $type")
            call.setRemoteDescription(type, sdp)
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
        val call = rtc ?: return
        val muted = !_state.value.call.muted
        call.setMuted(muted)
        _state.value = _state.value.copy(call = _state.value.call.copy(muted = muted))
    }

    /**
     * The camera button on a live call.
     *
     * On a voice call it opens the camera, adds its track to the call that is already running and
     * offers the change on the same connection, so the call becomes a video call without being
     * dropped. Pressing it again stops sending video and the call is a voice call again.
     */
    fun toggleVideo() {
        val engine = rtc ?: return
        val current = _state.value.call
        val peerId = current.peerId ?: return
        val turningOn = !current.videoEnabled || !engine.hasLocalVideo
        if (!engine.setVideoCall(turningOn)) return
        _state.value = _state.value.copy(
            call = current.copy(
                video = turningOn || current.video,
                videoEnabled = turningOn,
                cameras = engine.cameraCount()
            )
        )
        lan.sendControl(peerId, FrameType.CALL_VIDEO, JSONObject().put("on", turningOn))
    }

    fun switchCamera() {
        rtc?.switchCamera()
    }

    /** The speaker button: a voice call can be put on the speaker, a video call taken off it. */
    fun toggleSpeaker() {
        val call = rtc ?: return
        val speaker = !_state.value.call.speaker
        call.setSpeaker(speaker)
        _state.value = _state.value.copy(call = _state.value.call.copy(speaker = speaker))
    }

    /**
     * The other side is sending video even though the invite did not say so. Treat the call as a
     * video call so the picture has somewhere to land instead of being decoded into nothing.
     */
    private fun onRemoteVideo(peerId: String) {
        val current = _state.value.call
        if (current.peerId != peerId || current.video) return
        _state.value = _state.value.copy(call = current.copy(video = true))
    }

    private fun onRtcState(peerId: String, state: RtcState) {
        val current = _state.value.call
        CallLog.add("state $state for $peerId")
        if (current.peerId != peerId) return
        when (state) {
            RtcState.Connected -> {
                if (!current.connected) {
                    _state.value = _state.value.copy(
                        call = current.copy(
                            state = CallState.Active,
                            connected = true,
                            failed = false,
                            startedAt = System.currentTimeMillis()
                        )
                    )
                    startDurationLimit(peerId)
                }
            }

            RtcState.Failed -> {
                _state.value = _state.value.copy(
                    call = _state.value.call.copy(failed = true, connected = false)
                )
            }

            else -> Unit
        }
    }

    private fun failCall(peerId: String) {
        if (_state.value.call.peerId != peerId) return
        _state.value = _state.value.copy(call = _state.value.call.copy(failed = true))
    }

    private fun finishCall(peerId: String) {
        CallLog.add("call with $peerId finished")
        stopRingTimeout()
        stopDurationLimit()
        Ringer.stop()
        val engine = rtc
        rtc = null
        Notifications.cancel(getApplication<Application>(), peerId.hashCode() + 1)
        _state.value = _state.value.copy(call = CallUi())
        // Let the call screen leave the composition before the EGL context and camera go away.
        mainHandler.postDelayed({ engine?.release() }, 500L)
    }

    val downloadFolder: String
        get() = lan.receivedFolder

    val localIp: String
        get() = cachedIp

    fun selectTab(tab: Tab) {
        _state.value = _state.value.copy(tab = tab)
    }

    fun openWifiInfo() {
        _state.value = _state.value.copy(wifiInfoOpen = true)
    }

    fun closeWifiInfo() {
        _state.value = _state.value.copy(wifiInfoOpen = false)
    }

    fun openSsidProbe() {
        _state.value = _state.value.copy(ssidProbeOpen = true)
    }

    fun closeSsidProbe() {
        _state.value = _state.value.copy(ssidProbeOpen = false)
    }

    /** The owner paired the device: it keeps a token and from now on pulls with nothing shown. */
    fun approveTrust() {
        val request = _state.value.trustRequest ?: return
        val entry = trustStore.add(request.peerId, request.name)
        lan.sendTrust(request.peerId, true, entry.token)
        _state.value = _state.value.copy(
            trustRequest = null,
            trustedDevices = trustStore.all()
        )
    }

    fun denyTrust() {
        val request = _state.value.trustRequest ?: return
        lan.sendTrust(request.peerId, false, null)
        _state.value = _state.value.copy(trustRequest = null)
    }

    fun revokeTrust(deviceId: String) {
        trustStore.remove(deviceId)
        _state.value = _state.value.copy(trustedDevices = trustStore.all())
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
            storage = buildStorage(),
            user = ftpUser,
            pass = settingsStore.ftpPin,
            localIp = ip,
            port = FtpServer.DEFAULT_PORT,
            requirePin = !settings.adminMode,
            allowDelete = settings.ftpAllowDelete,
            onTransfer = { line ->
                mainHandler.post { _state.value = _state.value.copy(transferLine = line) }
            }
        )
        val started = server.start()
        ftpServer = if (started) server else null
        ftpIp = ip
        _state.value = _state.value.copy(
            ftpRunning = started,
            ftpAddress = if (started) "ftp://$ip:${FtpServer.DEFAULT_PORT}" else ""
        )
    }

    /**
     * What the FTP server can see: the folders the owner shared, and the folder the app receives
     * into. Nothing else, because nothing else was granted.
     */
    private fun buildStorage(): SharedStorage {
        val roots = ArrayList<Pair<String, com.qareeb.app.core.Storage>>()
        val received = File(lan.receivedFolder)
        received.mkdirs()
        roots.add("qareeb" to FileStorage(received))
        sharedFolders.load().forEach { folder ->
            if (!sharedFolders.isUsable(folder)) return@forEach
            val uri = runCatching { Uri.parse(folder.uri) }.getOrNull() ?: return@forEach
            roots.add(folder.name to TreeStorage(getApplication(), uri))
        }
        return SharedStorage(roots)
    }

    fun openSharedFolders() {
        _state.value = _state.value.copy(sharedFoldersOpen = true)
    }

    fun closeSharedFolders() {
        _state.value = _state.value.copy(sharedFoldersOpen = false)
    }

    /** The owner picked a folder in the system picker: keep it, then serve it. */
    fun addSharedFolder(treeUri: Uri) {
        viewModelScope.launch(Dispatchers.IO) {
            val added = sharedFolders.add(treeUri)
            val folders = sharedFolders.load()
            withContext(Dispatchers.Main) {
                _state.value = _state.value.copy(
                    sharedFolders = folders,
                    notice = if (added == null) null else "تمت مشاركة ${added.name}"
                )
            }
            if (added != null) restartFtpServer()
        }
    }

    fun removeSharedFolder(name: String) {
        viewModelScope.launch(Dispatchers.IO) {
            sharedFolders.remove(name)
            val folders = sharedFolders.load()
            withContext(Dispatchers.Main) {
                _state.value = _state.value.copy(sharedFolders = folders)
            }
            restartFtpServer()
        }
    }

    fun setFtpAllowDelete(allowed: Boolean) {
        updateSettings(settings.copy(ftpAllowDelete = allowed))
        viewModelScope.launch(Dispatchers.IO) { restartFtpServer() }
    }

    private fun restartFtpServer() {
        if (!settings.ftpEnabled) return
        stopFtpServer()
        startFtpServer()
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
        if (_state.value.settings.saveHistory) chatStore.save(peerId, updated)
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
        if (_state.value.settings.saveHistory) chatStore.save(peerId, updated)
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
        if (updated.saveHistory != settings.saveHistory) applyHistorySetting(updated.saveHistory)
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
            is LanEvent.TrustRequested -> {
                // The prompt is raised by the trustRequester callback; nothing else to do here.
            }

            is LanEvent.Connected -> {
                connectedPeers.add(event.peerId)
                latencies[event.peerId] = event.rttMs
                publish()
                flushOutbox(event.peerId)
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

            is LanEvent.FileInterrupted -> {
                // The partial stays on disk, so the next attempt continues from it.
                finishProgress(event.peerId, event.transferId)
                addItem(
                    event.peerId,
                    ChatItem(
                        id = newId("i"),
                        mine = false,
                        ts = System.currentTimeMillis(),
                        text = getApplication<Application>().getString(
                            com.qareeb.app.R.string.file_incomplete,
                            event.name,
                            event.received,
                            event.size
                        ),
                        failed = true
                    )
                )
            }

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
                CallLog.start(File(lan.receivedFolder), "invite from ${event.peerId} video=${event.video}")
                if (_state.value.call.state != CallState.Idle) {
                    lan.sendControl(event.peerId, FrameType.CALL_DECLINE)
                } else {
                    val name = peers[event.peerId]?.name ?: ""
                    if (event.avatar.isNotEmpty()) {
                        DevicePhoto.cacheRemote(getApplication(), event.peerId, event.avatar)
                    }
                    _state.value = _state.value.copy(
                        call = CallUi(
                            state = CallState.Incoming,
                            peerId = event.peerId,
                            peerName = name,
                            video = event.video,
                            videoEnabled = event.video,
                            speaker = defaultRouteFor(event.video) == CallAudioRoute.Speaker,
                            avatarPath = DevicePhoto.cachedPath(getApplication(), event.peerId)
                        )
                    )
                    Notifications.incomingCall(
                        getApplication<Application>(),
                        event.peerId,
                        name,
                        video = event.video
                    )
                    // The notification is the notice; this is the ring. It loops until the call is
                    // answered, declined or abandoned.
                    Ringer.start(getApplication<Application>(), settings.ringtone)
                    startRingTimeout(event.peerId)
                }
            }

            is LanEvent.CallAccepted -> {
                CallLog.add("the other side accepted")
                if (_state.value.call.state == CallState.Outgoing) {
                    // The inviter makes the offer, so there is never a glare.
                    rtc?.createOffer()
                }
            }

            is LanEvent.CallVideo -> {
                val current = _state.value.call
                if (current.peerId == event.peerId && current.state != CallState.Idle) {
                    CallLog.add("the other side turned its camera ${if (event.on) "on" else "off"}")
                    _state.value = _state.value.copy(
                        call = current.copy(video = event.on || current.videoEnabled)
                    )
                }
            }

            is LanEvent.CallSdp -> {
                if (_state.value.call.peerId == event.peerId) {
                    val engine = rtc
                    if (engine == null) {
                        CallLog.add("${event.type} arrived before the engine; holding it")
                        pendingSdp = event.type to event.sdp
                    } else {
                        engine.setRemoteDescription(event.type, event.sdp)
                    }
                }
            }

            is LanEvent.CallIce -> {
                if (_state.value.call.peerId == event.peerId) {
                    rtc?.addRemoteIce(event.sdpMid, event.sdpMLineIndex, event.candidate)
                }
            }

            is LanEvent.CallDeclined -> finishCall(event.peerId)

            is LanEvent.CallEnded -> finishCall(event.peerId)

            is LanEvent.CallLimitReached -> endAtLimit(event.peerId)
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
        if (!item.pending) persist(peerId, item)
    }

    /**
     * One gate for everything written to disk. With saving off, nothing is written at all, so there
     * is nothing left behind to find later.
     */
    private fun persist(peerId: String, item: ChatItem) {
        if (!_state.value.settings.saveHistory) return
        chatStore.append(peerId, item)
    }

    /** Turning saving off also removes what was already written, so the promise is complete. */
    private fun applyHistorySetting(save: Boolean) {
        if (save) return
        chatStore.clear()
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
        if (_state.value.settings.saveHistory) chatStore.save(peerId, updated)
    }

    private fun markPendingFailed(peerId: String) {
        val chats = _state.value.chats.toMutableMap()
        val list = chats[peerId] ?: return
        val updated = list.map { item ->
            if (item.progress != null) item.copy(failed = true, progress = null) else item
        }
        chats[peerId] = updated
        _state.value = _state.value.copy(chats = chats, notice = "send_failed")
        if (_state.value.settings.saveHistory) chatStore.save(peerId, updated)
    }

    private fun markFailed(peerId: String, itemId: String) {
        val chats = _state.value.chats.toMutableMap()
        val list = chats[peerId] ?: return
        val updated = list.map { item ->
            if (item.id == itemId) item.copy(failed = true, progress = null) else item
        }
        chats[peerId] = updated
        _state.value = _state.value.copy(chats = chats, notice = "send_failed")
        if (_state.value.settings.saveHistory) chatStore.save(peerId, updated)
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

    private fun saveCroppedPhoto(bitmap: android.graphics.Bitmap): String? = try {
        val dir = File(getApplication<Application>().filesDir, "profile").apply { mkdirs() }
        val target = File(dir, "avatar.jpg")
        FileOutputStream(target).use { out ->
            bitmap.compress(android.graphics.Bitmap.CompressFormat.JPEG, 92, out)
        }
        target.absolutePath
    } catch (e: Exception) {
        profile?.photoPath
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
        rtc?.release()
        rtc = null
        discovery.stop()
        lan.stop()
        super.onCleared()
    }
}
