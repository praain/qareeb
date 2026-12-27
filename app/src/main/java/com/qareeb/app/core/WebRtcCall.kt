package com.qareeb.app.core

import android.content.Context
import android.media.AudioAttributes
import android.media.MediaRecorder
import android.net.ConnectivityManager
import android.net.LinkProperties
import android.net.Network
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.util.Log
import org.json.JSONObject
import org.webrtc.AudioSource
import org.webrtc.AudioTrack
import org.webrtc.Camera1Enumerator
import org.webrtc.Camera2Enumerator
import org.webrtc.CameraEnumerator
import org.webrtc.CameraVideoCapturer
import org.webrtc.DataChannel
import org.webrtc.DefaultVideoDecoderFactory
import org.webrtc.DefaultVideoEncoderFactory
import org.webrtc.EglBase
import org.webrtc.IceCandidate
import org.webrtc.IceCandidateErrorEvent
import org.webrtc.MediaConstraints
import org.webrtc.MediaStream
import org.webrtc.PeerConnection
import org.webrtc.PeerConnectionFactory
import org.webrtc.RTCStats
import org.webrtc.RtpParameters
import org.webrtc.RtpReceiver
import org.webrtc.RtpTransceiver
import org.webrtc.SdpObserver
import org.webrtc.SessionDescription
import org.webrtc.SurfaceTextureHelper
import org.webrtc.SurfaceViewRenderer
import org.webrtc.VideoSource
import org.webrtc.VideoTrack
import org.webrtc.audio.JavaAudioDeviceModule
import java.util.Locale
import java.util.concurrent.atomic.AtomicBoolean

/** What the call engine reports back to the app. */
enum class RtcState { Connecting, Connected, Disconnected, Failed }

/**
 * One WebRTC call between two phones on the same network.
 *
 * Signalling rides on the Qareeb TCP link that is already open: SDP and ICE travel as frames, so a
 * call never touches the internet. No STUN or TURN server is configured, which means the only
 * candidates are the phones' own addresses on the Wi-Fi network, exactly what a same-network call
 * needs. Both sides are on the same subnet, so host candidates connect directly.
 *
 * The inviter always creates the offer; the answerer creates its peer connection when the user
 * accepts, before the offer can arrive.
 */
class WebRtcCall(
    private val context: Context,
    val peerId: String,
    val video: Boolean,
    /** True when this phone made the call. The inviter owns the offer, and owns the restart. */
    private val inviter: Boolean,
    private val signal: (FrameType, JSONObject) -> Unit,
    private val onState: (RtcState) -> Unit,
    private val onRemoteVideo: () -> Unit = {}
) {
    val eglBase: EglBase = EglBase.create()
    val eglContext: EglBase.Context
        get() = eglBase.eglBaseContext

    private var factory: PeerConnectionFactory? = null
    private var audioModule: JavaAudioDeviceModule? = null
    private var peer: PeerConnection? = null
    private var audioSource: AudioSource? = null
    private var audioTrack: AudioTrack? = null
    private var videoSource: VideoSource? = null
    private var videoTrack: VideoTrack? = null
    private var capturer: CameraVideoCapturer? = null
    private var textureHelper: SurfaceTextureHelper? = null
    private var localRenderer: SurfaceViewRenderer? = null
    private var remoteRenderer: SurfaceViewRenderer? = null
    private var remoteVideo: VideoTrack? = null

    /** What the other side has actually sent us, for the call screen's status lines. */
    @Volatile
    var remoteAudioArrived: Boolean = false
        private set

    @Volatile
    var remoteVideoArrived: Boolean = false
        private set

    @Volatile
    var connectionState: String = "new"
        private set
    private val queuedIce = mutableListOf<IceCandidate>()
    private var remoteDescriptionSet = false
    private var localCandidates = 0
    private var remoteCandidates = 0
    private val closed = AtomicBoolean(false)

    private val mainHandler = Handler(Looper.getMainLooper())

    /**
     * Decides when a dead connection is worth repairing. A Wi-Fi handover reports several address
     * changes in a row and ICE flickers while it settles, so the decision is not "react to every
     * event" but "react once, and only when reacting can help".
     */
    private val icePolicy = IceRestartPolicy()

    /** The addresses the call's candidates were gathered on, and what they are now. */
    private var fingerprint: NetworkFingerprint? = null
    private var networkCallback: ConnectivityManager.NetworkCallback? = null
    private var pendingCheck: Runnable? = null

    /**
     * Runs a peer-connection call on the main thread, never inside another call's callback.
     *
     * Nesting setLocalDescription or createAnswer inside a completion handler stalls silently on
     * this stack: no answer, no candidates, no error. That is exactly how a call rings, gets
     * answered, and then never starts, so every negotiation step is queued here instead.
     */
    private fun onMain(block: () -> Unit) {
        mainHandler.post { if (!closed.get()) block() }
    }

    private val audioRouter = AudioRouter(context)

    /** Where the call's sound comes out right now. */
    var route: CallAudioRoute = defaultRouteFor(video)
        private set

    var muted: Boolean = false
        private set

    var videoEnabled: Boolean = true
        private set

    val isVideo: Boolean
        get() = video

    /** Whether this phone has a camera track in the call, so the UI knows to show a preview. */
    val hasLocalVideo: Boolean
        get() = videoTrack != null

    /** Whether the other side has a video track in this call, so the screen knows to show it. */
    val hasRemoteVideo: Boolean
        get() = remoteVideo != null

    /** How many cameras this phone has: the flip button is only useful with two. */
    fun cameraCount(): Int = try {
        val enumerator: CameraEnumerator =
            if (Camera2Enumerator.isSupported(context)) Camera2Enumerator(context)
            else Camera1Enumerator(true)
        enumerator.deviceNames.size
    } catch (e: Exception) {
        0
    }

    /**
     * Turns the live call into a video call, or stops sending video again.
     *
     * The first time, the camera is opened and its track added to the connection that is already
     * carrying the audio, and this side makes a new offer on it: the same call, renegotiated,
     * never a second one. Turning it off only stops sending; the audio does not pause and the
     * connection stays up, so turning it on again needs no new negotiation.
     */
    fun setVideoCall(on: Boolean): Boolean {
        if (closed.get()) return false
        val connection = peer ?: return false
        val built = factory ?: return false
        if (!on) {
            videoEnabled = false
            videoTrack?.setEnabled(false)
            CallLog.add("camera off: the call keeps its audio and its connection")
            return true
        }
        if (videoTrack == null) {
            if (connection.signalingState() != PeerConnection.SignalingState.STABLE) {
                CallLog.add("camera on held: signalling is ${connection.signalingState()}")
                return false
            }
            startCamera(built, connection)
            if (videoTrack == null) {
                CallLog.add("no camera to add to this call")
                return false
            }
            CallLog.add("camera added to the live call, offering again")
            negotiate(offer = true)
        } else {
            videoTrack?.setEnabled(true)
        }
        videoEnabled = true
        return true
    }

    /** Builds the factory, the peer connection and the local tracks. Call on the main thread. */
    fun prepare(): Boolean {
        if (factory != null) return true
        CallLog.add("prepare video=$video peer=$peerId")
        return try {
            PeerConnectionFactory.initialize(
                PeerConnectionFactory.InitializationOptions.builder(context)
                    .setEnableInternalTracer(false)
                    .createInitializationOptions()
            )
            val audio = JavaAudioDeviceModule.builder(context)
                .setUseHardwareAcousticEchoCanceler(
                    JavaAudioDeviceModule.isBuiltInAcousticEchoCancelerSupported()
                )
                .setUseHardwareNoiseSuppressor(
                    JavaAudioDeviceModule.isBuiltInNoiseSuppressorSupported()
                )
                .setUseLowLatency(true)
                .setAudioSource(MediaRecorder.AudioSource.VOICE_COMMUNICATION)
                // Full band, not the narrow band a phone call usually settles on: 48 kHz in and
                // out, one channel, which is what Opus is happiest with. The old setup left the
                // rate to the device, and several phones hand back 16 kHz for a voice source,
                // which is why the call sounded like a landline.
                .setSampleRate(AUDIO_SAMPLE_RATE)
                .setUseStereoInput(false)
                .setUseStereoOutput(false)
                .setAudioAttributes(
                    AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                        .build()
                )
                .createAudioDeviceModule()
            audioModule = audio
            audioRouter.apply(route)

            val built = PeerConnectionFactory.builder()
                .setOptions(PeerConnectionFactory.Options())
                .setAudioDeviceModule(audio)
                .setVideoEncoderFactory(DefaultVideoEncoderFactory(eglContext, true, true))
                .setVideoDecoderFactory(DefaultVideoDecoderFactory(eglContext))
                .createPeerConnectionFactory()
            factory = built

            val connection = built.createPeerConnection(configuration(), observer) ?: return false
            peer = connection
            CallLog.add("peer connection built")

            // The processing is asked for by name instead of trusting defaults: echo control,
            // gain control, noise suppression and the high-pass filter all on.
            val source = built.createAudioSource(audioConstraints())
            audioSource = source
            val track = built.createAudioTrack("qareeb-audio", source)
            audioTrack = track
            connection.addTrack(track, listOf(STREAM_ID))
            CallLog.add("local audio track added")
            applyAudioQuality()

            if (video) startCamera(built, connection)
            act(icePolicy.decide(IceTrigger.Started, inviter, signalingStable(), now()), IceTrigger.Started)
            watchNetwork()
            onState(RtcState.Connecting)
            true
        } catch (e: Exception) {
            Log.w(TAG, "could not prepare the call", e)
            CallLog.add("prepare failed: ${e.message}")
            release()
            false
        }
    }

    /**
     * One reading of what the audio is actually doing: codec, its rate, the send bitrate, and what
     * the other side's stream looks like on arrival. Written once per call so "the sound is bad"
     * can be checked against numbers instead of an impression.
     */
    private fun reportAudio() {
        val connection = peer ?: return
        runCatching {
            connection.getStats { report ->
                runCatching {
                    var codec = "?"
                    var sent = "?"
                    var lost = "?"
                    var jitter = "?"
                    var level = "?"
                    for (stat in report.statsMap.values) {
                        when (stat.type) {
                            "codec" -> {
                                val mime = stat.memberText("mimeType") ?: continue
                                if (mime.contains("opus", ignoreCase = true)) {
                                    codec = mime.substringAfter('/') + " " +
                                        stat.memberNumber("clockRate") + "Hz " +
                                        stat.memberNumber("channels") + "ch"
                                }
                            }
                            "outbound-rtp" -> if (stat.memberText("kind") == "audio") {
                                sent = stat.memberNumber("targetBitrate")
                            }
                            "inbound-rtp" -> if (stat.memberText("kind") == "audio") {
                                lost = stat.memberNumber("packetsLost")
                                jitter = stat.memberNumber("jitter")
                                level = stat.memberNumber("audioLevel")
                            }
                        }
                    }
                    CallLog.add("audio codec=$codec send=$sent lost=$lost jitter=$jitter level=$level")
                }
            }
        }
    }

    // The stats map holds plain values in this build of the WebRTC library, not the
    // wrapped member type the older API had, so read them as they come.
    private fun RTCStats.memberText(name: String): String? = members[name]?.toString()

    private fun RTCStats.memberNumber(name: String): String =
        when (val value = members[name]) {
            null -> "?"
            is Double -> String.format(Locale.US, "%.1f", value)
            is Float -> String.format(Locale.US, "%.1f", value)
            else -> value.toString()
        }

    /** What the audio pipeline is asked to do with the microphone and the speaker. */
    private fun audioConstraints(): MediaConstraints = MediaConstraints().apply {
        mandatory.add(MediaConstraints.KeyValuePair("googEchoCancellation", "true"))
        mandatory.add(MediaConstraints.KeyValuePair("googAutoGainControl", "true"))
        mandatory.add(MediaConstraints.KeyValuePair("googNoiseSuppression", "true"))
        mandatory.add(MediaConstraints.KeyValuePair("googHighpassFilter", "true"))
        mandatory.add(MediaConstraints.KeyValuePair("googTypingNoiseDetection", "true"))
        mandatory.add(MediaConstraints.KeyValuePair("googAudioMirroring", "false"))
    }

    private fun configuration(): PeerConnection.RTCConfiguration =
        PeerConnection.RTCConfiguration(emptyList<PeerConnection.IceServer>()).apply {
            sdpSemantics = PeerConnection.SdpSemantics.UNIFIED_PLAN
            bundlePolicy = PeerConnection.BundlePolicy.MAXBUNDLE
            rtcpMuxPolicy = PeerConnection.RtcpMuxPolicy.REQUIRE
            // UDP only: the phones are on one Wi-Fi network, so TCP candidates only add delay.
            tcpCandidatePolicy = PeerConnection.TcpCandidatePolicy.DISABLED
            continualGatheringPolicy = PeerConnection.ContinualGatheringPolicy.GATHER_ONCE
            iceCandidatePoolSize = 0
            enableCpuOveruseDetection = true
            audioJitterBufferMaxPackets = 50
            audioJitterBufferFastAccelerate = true
        }

    private fun startCamera(built: PeerConnectionFactory, connection: PeerConnection) {
        val enumerator: CameraEnumerator =
            if (Camera2Enumerator.isSupported(context)) Camera2Enumerator(context)
            else Camera1Enumerator(true)
        val names = enumerator.deviceNames
        if (names.isEmpty()) {
            Log.w(TAG, "no camera available")
            return
        }
        val front = names.firstOrNull { enumerator.isFrontFacing(it) } ?: names[0]
        val camera = enumerator.createCapturer(front, object : CameraVideoCapturer.CameraEventsHandler {
            override fun onCameraError(errorDescription: String?) {
                Log.w(TAG, "camera error: $errorDescription")
            }

            override fun onCameraDisconnected() = Unit
            override fun onCameraFreezed(errorDescription: String?) = Unit
            override fun onCameraOpening(cameraId: String?) = Unit
            override fun onFirstFrameAvailable() = Unit
            override fun onCameraClosed() = Unit
        }) ?: return
        capturer = camera
        val helper = SurfaceTextureHelper.create("QareebCamera", eglContext)
        textureHelper = helper
        val source = built.createVideoSource(camera.isScreencast)
        videoSource = source
        camera.initialize(helper, context, source.capturerObserver)
        camera.startCapture(CAPTURE_WIDTH, CAPTURE_HEIGHT, CAPTURE_FPS)
        CallLog.add("capture $CAPTURE_WIDTH x $CAPTURE_HEIGHT at $CAPTURE_FPS on $front")
        val track = built.createVideoTrack("qareeb-video", source)
        videoTrack = track
        connection.addTrack(track, listOf(STREAM_ID))
        applyVideoQuality()
    }

    /** The inviter's side: build the offer and send it. */
    fun createOffer() = negotiate(offer = true)

    private fun createAnswer() = negotiate(offer = false)

    /**
     * Re-gathers candidates on the network the phone is on now and renegotiates the call.
     *
     * The old candidates point at an address that no longer exists, so a plain renegotiation would
     * only repeat them. `IceRestart` starts a new generation of candidates and a new ufrag, which
     * is the difference between repairing the call and re-announcing the broken one.
     *
     * Returns false when the restart was not started: no call, or a negotiation is already in
     * flight and a second offer would collide with it.
     */
    fun restartIce(reason: String): Boolean {
        if (closed.get()) return false
        val connection = peer ?: return false
        val state = connection.signalingState()
        if (state != PeerConnection.SignalingState.STABLE) {
            CallLog.add("restart ($reason) held: signalling is $state")
            return false
        }
        CallLog.add("restart ($reason)")
        negotiate(offer = true, iceRestart = true)
        // If the other side never answers, the call sits in HAVE_LOCAL_OFFER and every later
        // restart is held. Say so in the trace rather than leaving a silent stuck call.
        mainHandler.postDelayed({
            if (!closed.get() && peer?.signalingState() == PeerConnection.SignalingState.HAVE_LOCAL_OFFER) {
                CallLog.add("the restart offer was never answered")
            }
        }, RESTART_ANSWER_TIMEOUT_MS)
        return true
    }

    private fun negotiate(offer: Boolean, iceRestart: Boolean = false) = onMain {
        val connection = peer ?: return@onMain
        val observer = object : SdpObserver {
            override fun onCreateSuccess(description: SessionDescription?) {
                if (description == null) return
                CallLog.add("created ${describe(description)}")
                onMain {
                    connection.setLocalDescription(object : NoopSdpObserver() {
                        override fun onSetSuccess() {
                            sendDescription(description)
                            applyVideoQuality()
                        }

                        override fun onSetFailure(error: String?) {
                            CallLog.add("local description refused: $error")
                            onState(RtcState.Failed)
                        }
                    }, description)
                }
            }

            override fun onSetSuccess() = Unit
            override fun onCreateFailure(error: String?) {
                Log.w(TAG, "create failed: $error")
                CallLog.add("create ${if (offer) "offer" else "answer"} failed: $error")
                onState(RtcState.Failed)
            }

            override fun onSetFailure(error: String?) = Unit
        }
        if (offer) connection.createOffer(observer, offerConstraints(iceRestart))
        else connection.createAnswer(observer, ANSWER_CONSTRAINTS)
    }

    private fun sendDescription(description: SessionDescription) {
        CallLog.add("sending ${describe(description)}")
        signal(
            FrameType.CALL_SDP,
            JSONObject()
                .put("type", description.type.canonicalForm())
                .put("sdp", description.description)
        )
    }

    /** The answerer's side: apply the offer, then answer. */
    fun setRemoteDescription(type: String, sdp: String) = onMain {
        val connection = peer
        if (connection == null) {
            CallLog.add("remote $type arrived with no peer connection")
            return@onMain
        }
        CallLog.add("remote $type m-lines=${kinds(sdp)}")
        if (type == "offer" && connection.signalingState() == PeerConnection.SignalingState.HAVE_LOCAL_OFFER) {
            // Both sides tried to repair the call at the same moment. Ours is already on its way
            // out; applying theirs on top of it would fail and end the call.
            CallLog.add("glare: keeping our own offer, dropping theirs")
            return@onMain
        }
        if (video && !kinds(sdp).contains("video")) {
            // The answer can only mirror the offer, so a video call with an audio-only offer is
            // an audio call however it was started.
            CallLog.add("no video m-line in the offer: this call is audio only")
        }
        val parsed = SessionDescription(
            if (type == "offer") SessionDescription.Type.OFFER else SessionDescription.Type.ANSWER,
            sdp
        )
        connection.setRemoteDescription(object : NoopSdpObserver() {
            override fun onSetSuccess() {
                remoteDescriptionSet = true
                CallLog.add("remote $type applied")
                onMain {
                    flushQueuedIce()
                    applyVideoQuality()
                    if (type == "offer") createAnswer()
                }
            }

            override fun onSetFailure(error: String?) {
                Log.w(TAG, "setRemoteDescription failed: $error")
                CallLog.add("remote description refused: $error")
                onState(RtcState.Failed)
            }
        }, parsed)
    }

    fun addRemoteIce(sdpMid: String, sdpMLineIndex: Int, candidate: String) = onMain {
        if (candidate.isEmpty()) return@onMain
        remoteCandidates += 1
        val ice = IceCandidate(sdpMid.ifEmpty { null }, sdpMLineIndex, candidate)
        if (!remoteDescriptionSet) {
            queuedIce.add(ice)
            return@onMain
        }
        try {
            peer?.addIceCandidate(ice)
        } catch (e: Exception) {
            Log.w(TAG, "could not add a candidate", e)
            CallLog.add("candidate refused: ${e.message}")
        }
    }

    private fun flushQueuedIce() {
        val pending = queuedIce.toList()
        queuedIce.clear()
        pending.forEach { ice ->
            try {
                peer?.addIceCandidate(ice)
            } catch (e: Exception) {
                Log.w(TAG, "could not add a queued candidate", e)
            }
        }
    }

    /**
     * 720p at 30 frames, up to 1.5 Mbit/s, and the encoder holds the resolution and gives up
     * frames instead: on a home network the bandwidth is there, and the other side should see a
     * sharp picture. Giving up resolution first is what leaves a call looking soft.
     */
    private fun applyVideoQuality() = onMain {
        if (!video) return@onMain
        val connection = peer ?: return@onMain
        val sender = connection.senders.firstOrNull { it.track()?.kind() == "video" } ?: return@onMain
        val parameters = sender.parameters ?: return@onMain
        parameters.degradationPreference = RtpParameters.DegradationPreference.MAINTAIN_RESOLUTION
        parameters.encodings?.forEach { encoding ->
            encoding.maxBitrateBps = VIDEO_MAX_BITRATE
            encoding.minBitrateBps = VIDEO_MIN_BITRATE
            encoding.maxFramerate = CAPTURE_FPS
        }
        if (!sender.setParameters(parameters)) {
            Log.w(TAG, "the video sender refused the quality parameters")
            CallLog.add("video sender refused its parameters")
        }
    }

    /** 48 kbit/s Opus instead of the roughly 32 kbit/s a voice call starts from. */
    private fun applyAudioQuality() = onMain {
        val connection = peer ?: return@onMain
        val sender = connection.senders.firstOrNull { it.track()?.kind() == "audio" } ?: return@onMain
        val parameters = sender.parameters ?: return@onMain
        parameters.encodings?.forEach { it.maxBitrateBps = AUDIO_MAX_BITRATE }
        if (!sender.setParameters(parameters)) {
            Log.w(TAG, "the audio sender refused the bitrate")
            CallLog.add("audio sender refused its bitrate")
        }
    }

    fun attachLocalRenderer(view: SurfaceViewRenderer) {
        localRenderer = view
        videoTrack?.addSink(view)
    }

    fun detachLocalRenderer(view: SurfaceViewRenderer) {
        if (localRenderer === view) localRenderer = null
        videoTrack?.removeSink(view)
    }

    fun attachRemoteRenderer(view: SurfaceViewRenderer) {
        remoteRenderer = view
        remoteVideo?.addSink(view)
    }

    fun detachRemoteRenderer(view: SurfaceViewRenderer) {
        if (remoteRenderer === view) remoteRenderer = null
        remoteVideo?.removeSink(view)
    }

    /** The speaker button: swap the output and remember where it went. */
    fun setSpeaker(on: Boolean) {
        route = if (on) CallAudioRoute.Speaker else CallAudioRoute.Earpiece
        audioRouter.apply(route)
    }

    fun setMuted(value: Boolean) {
        muted = value
        audioTrack?.setEnabled(!value)
    }

    fun setVideoEnabled(value: Boolean) {
        videoEnabled = value
        videoTrack?.setEnabled(value)
    }

    fun switchCamera() {
        try {
            capturer?.switchCamera(null)
        } catch (e: Exception) {
            Log.w(TAG, "could not switch the camera", e)
        }
    }

    fun release() {
        if (!closed.compareAndSet(false, true)) return
        stopWatchingNetwork()
        try {
            capturer?.stopCapture()
        } catch (e: Exception) {
            // The camera may already be gone.
        }
        capturer?.dispose()
        capturer = null
        textureHelper?.dispose()
        textureHelper = null
        localRenderer?.let { videoTrack?.removeSink(it) }
        remoteRenderer?.let { remoteVideo?.removeSink(it) }
        localRenderer = null
        remoteRenderer = null
        remoteVideo = null
        videoTrack?.dispose()
        videoTrack = null
        videoSource?.dispose()
        videoSource = null
        audioTrack?.dispose()
        audioTrack = null
        audioSource?.dispose()
        audioSource = null
        peer?.close()
        peer?.dispose()
        peer = null
        factory?.dispose()
        factory = null
        audioModule?.release()
        audioModule = null
        audioRouter.restore()
        try {
            eglBase.release()
        } catch (e: Exception) {
            // Already released.
        }
    }

    /**
     * Watches the phone's own addresses for the length of the call.
     *
     * A call's candidates are host addresses; when they change, the call cannot know unless
     * someone compares them. This is that comparison. Only the default network is watched, and
     * only while a call exists.
     */
    private fun watchNetwork() {
        val manager = context.getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager
            ?: return
        if (networkCallback != null) return
        val callback = object : ConnectivityManager.NetworkCallback() {
            override fun onLinkPropertiesChanged(network: Network, properties: LinkProperties) =
                consider(properties)

            override fun onAvailable(network: Network) {
                manager.getLinkProperties(network)?.let { consider(it) }
            }

            override fun onLost(network: Network) {
                CallLog.add("the default network went away")
            }
        }
        networkCallback = callback
        runCatching { manager.registerDefaultNetworkCallback(callback) }
            .onFailure { CallLog.add("could not watch the network: ${it.message}") }
    }

    private fun stopWatchingNetwork() {
        val callback = networkCallback ?: return
        networkCallback = null
        runCatching {
            (context.getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager)
                ?.unregisterNetworkCallback(callback)
        }
        cancelPendingCheck()
    }

    private fun consider(properties: LinkProperties) {
        val current = NetworkFingerprint.of(
            properties.interfaceName,
            properties.linkAddresses.map { it.address?.hostAddress }
        )
        // The callback arrives on a binder thread; the comparison and the engine both live on
        // the main thread.
        mainHandler.post {
            if (closed.get()) return@post
            val before = fingerprint
            fingerprint = current
            if (!current.differsFrom(before)) return@post
            CallLog.add("the network changed: ${current.describe()} (was ${before?.describe() ?: "unknown"})")
            act(icePolicy.decide(IceTrigger.NetworkChanged, inviter, signalingStable(), now()), IceTrigger.NetworkChanged)
        }
    }

    private fun signalingStable(): Boolean =
        peer?.signalingState() == PeerConnection.SignalingState.STABLE

    private fun now(): Long = SystemClock.elapsedRealtime()

    private fun act(action: IceAction, trigger: IceTrigger) {
        cancelPendingCheck()
        when (action) {
            is IceAction.Restart -> restartIce(
                if (trigger == IceTrigger.Disconnected) "ice went quiet" else "the network changed"
            )

            is IceAction.Defer -> {
                val check = Runnable {
                    pendingCheck = null
                    if (closed.get()) return@Runnable
                    act(icePolicy.decide(trigger, inviter, signalingStable(), now()), trigger)
                }
                pendingCheck = check
                mainHandler.postDelayed(check, action.afterMs)
            }

            is IceAction.Hold -> {
                // Started and Recovered are not problems; only the other two are worth a line.
                if (trigger == IceTrigger.Disconnected || trigger == IceTrigger.NetworkChanged) {
                    CallLog.add("no restart ($trigger): ${action.reason}")
                }
            }
        }
    }

    private fun cancelPendingCheck() {
        pendingCheck?.let { mainHandler.removeCallbacks(it) }
        pendingCheck = null
    }

    private val observer = object : PeerConnection.Observer {
        override fun onSignalingChange(state: PeerConnection.SignalingState?) = Unit

        override fun onIceConnectionChange(state: PeerConnection.IceConnectionState?) {
            CallLog.add("ice $state, candidates out=$localCandidates in=$remoteCandidates")
            when (state) {
                PeerConnection.IceConnectionState.CONNECTED,
                PeerConnection.IceConnectionState.COMPLETED -> {
                    act(icePolicy.decide(IceTrigger.Recovered, inviter, signalingStable(), now()), IceTrigger.Recovered)
                    // Apply again once media flows: some stacks only take the send parameters
                    // after the negotiation has settled.
                    applyVideoQuality()
                    applyAudioQuality()
                    onState(RtcState.Connected)
                }

                // ICE gave up entirely. The grace period has already passed by the time this
                // arrives, so it is treated as the same problem, not a second one.
                PeerConnection.IceConnectionState.FAILED -> {
                    onState(RtcState.Failed)
                    act(icePolicy.decide(IceTrigger.Disconnected, inviter, signalingStable(), now()), IceTrigger.Disconnected)
                }

                PeerConnection.IceConnectionState.DISCONNECTED -> {
                    onState(RtcState.Disconnected)
                    act(icePolicy.decide(IceTrigger.Disconnected, inviter, signalingStable(), now()), IceTrigger.Disconnected)
                }
                else -> Unit
            }
        }

        override fun onStandardizedIceConnectionChange(state: PeerConnection.IceConnectionState?) = Unit
        /**
         * The peer connection's own state, which is the one that means media can flow.
         *
         * ICE can report CONNECTED while DTLS is still failing; this does not. It used to be
         * ignored, so a call that never carried a packet could still look alive.
         */
        override fun onConnectionChange(state: PeerConnection.PeerConnectionState?) {
            connectionState = state?.name ?: "unknown"
            CallLog.add("connection $connectionState")
            when (state) {
                PeerConnection.PeerConnectionState.CONNECTED -> {
                    applyVideoQuality()
                    applyAudioQuality()
                    // Five seconds in is long enough for the audio to have settled on a codec and
                    // a rate, so the log records what the call really got, not what was asked for.
                    mainHandler.postDelayed({ reportAudio() }, 5_000L)
                    onState(RtcState.Connected)
                }
                PeerConnection.PeerConnectionState.FAILED -> onState(RtcState.Failed)
                PeerConnection.PeerConnectionState.DISCONNECTED -> onState(RtcState.Disconnected)
                else -> Unit
            }
        }
        override fun onIceConnectionReceivingChange(receiving: Boolean) = Unit
        override fun onIceGatheringChange(state: PeerConnection.IceGatheringState?) = Unit

        override fun onIceCandidate(candidate: IceCandidate?) {
            val ice = candidate ?: return
            localCandidates += 1
            signal(
                FrameType.CALL_ICE,
                JSONObject()
                    .put("mid", ice.sdpMid ?: "")
                    .put("index", ice.sdpMLineIndex)
                    .put("candidate", ice.sdp)
            )
        }

        override fun onIceCandidateError(event: IceCandidateErrorEvent?) = Unit
        override fun onIceCandidatesRemoved(candidates: Array<out IceCandidate>?) = Unit
        override fun onAddStream(stream: MediaStream?) = Unit
        override fun onRemoveStream(stream: MediaStream?) = Unit
        override fun onDataChannel(channel: DataChannel?) = Unit
        override fun onRenegotiationNeeded() = Unit
        override fun onAddTrack(receiver: RtpReceiver?, streams: Array<out MediaStream>?) = Unit
        override fun onRemoveTrack(receiver: RtpReceiver?) = Unit

        override fun onTrack(transceiver: RtpTransceiver?) {
            val track = transceiver?.receiver?.track()
            if (track is VideoTrack) {
                CallLog.add("remote video track arrived")
                remoteVideoArrived = true
                remoteVideo = track
                remoteRenderer?.let { track.addSink(it) }
                onRemoteVideo()
            } else if (track != null) {
                // Audio needs no sink: the audio device module plays whatever arrives. It is
                // logged because "no sound" and "no audio track" are different problems.
                CallLog.add("remote " + track.kind() + " track arrived")
                if (track.kind() == "audio") remoteAudioArrived = true
            }
        }
    }

    private open class NoopSdpObserver : SdpObserver {
        override fun onCreateSuccess(description: SessionDescription?) = Unit
        override fun onSetSuccess() = Unit
        override fun onCreateFailure(error: String?) = Unit
        override fun onSetFailure(error: String?) = Unit
    }

    companion object {
        private const val TAG = "WebRtcCall"
        private const val STREAM_ID = "qareeb"
        private const val CAPTURE_WIDTH = 1280
        private const val CAPTURE_HEIGHT = 720
        private const val CAPTURE_FPS = 30
        private const val VIDEO_MAX_BITRATE = 1_500_000
        private const val VIDEO_MIN_BITRATE = 300_000
        /**
         * 64 kbit/s of Opus. A voice call starts around 32 and a music stream goes to 128; 64 is
         * where speech stops sounding compressed on a phone speaker, and it costs nothing on a
         * home network.
         */
        private const val AUDIO_MAX_BITRATE = 64_000
        private const val AUDIO_SAMPLE_RATE = 48_000
        private const val RESTART_ANSWER_TIMEOUT_MS = 8_000L

        private val OFFER_CONSTRAINTS = MediaConstraints().apply {
            mandatory.add(MediaConstraints.KeyValuePair("OfferToReceiveAudio", "true"))
            mandatory.add(MediaConstraints.KeyValuePair("OfferToReceiveVideo", "true"))
        }

        private val ANSWER_CONSTRAINTS = MediaConstraints()

        /**
         * The offer constraints, with or without an ICE restart.
         *
         * `IceRestart` is the only key the native offer builder reads: it drops the gathered
         * candidates, starts a new generation and puts a fresh ufrag in the description, so the
         * other side re-gathers too instead of keeping the dead address.
         */
        fun offerConstraints(iceRestart: Boolean): MediaConstraints =
            if (!iceRestart) OFFER_CONSTRAINTS
            else MediaConstraints().apply {
                OFFER_CONSTRAINTS.mandatory.forEach { mandatory.add(it) }
                mandatory.add(MediaConstraints.KeyValuePair("IceRestart", "true"))
            }

        /** The m-line kinds of a description, in order: an answer must mirror the offer. */
        fun kinds(sdp: String): String = mLineKinds(sdp)

        fun describe(description: SessionDescription): String =
            "${description.type.canonicalForm()} m-lines=${kinds(description.description)}"
    }
}
