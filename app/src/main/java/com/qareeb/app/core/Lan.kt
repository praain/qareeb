package com.qareeb.app.core

import android.content.Context
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.FileInputStream
import java.io.RandomAccessFile
import java.io.FileOutputStream
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.Socket
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.atomic.AtomicLong

/** What the app does with an incoming file. */
enum class FileDecision { Accept, Ask, Reject }

sealed interface LanEvent {
    data class Connected(val peerId: String, val peerName: String, val rttMs: Long) : LanEvent
    data class Disconnected(val peerId: String) : LanEvent
    data class TextReceived(val peerId: String, val text: String, val ts: Long) : LanEvent
    data class FileProgress(val peerId: String, val transferId: String, val transferred: Long, val total: Long) : LanEvent
    data class FileReceived(
        val peerId: String,
        val transferId: String,
        val name: String,
        val path: String,
        val size: Long,
        val mime: String,
        val pending: Boolean = false
    ) : LanEvent
    data class FileSent(
        val peerId: String,
        val transferId: String,
        val name: String,
        val path: String,
        val size: Long,
        val mime: String
    ) : LanEvent
    data class Failed(val peerId: String, val reason: String) : LanEvent
    data class CallInvite(
        val peerId: String,
        val udpPort: Int,
        val video: Boolean = false,
        /** A 256 px square JPEG of the caller's device picture, base64, or empty. */
        val avatar: String = ""
    ) : LanEvent
    data class CallSdp(val peerId: String, val type: String, val sdp: String) : LanEvent
    data class CallVideo(val peerId: String, val on: Boolean) : LanEvent
    data class CallIce(val peerId: String, val sdpMid: String, val sdpMLineIndex: Int, val candidate: String) : LanEvent
    data class CallAccepted(val peerId: String, val udpPort: Int) : LanEvent
    data class CallDeclined(val peerId: String) : LanEvent
    data class CallEnded(val peerId: String) : LanEvent
    data class CallLimitReached(val peerId: String) : LanEvent
    data class FileDeclined(val peerId: String, val name: String, val size: Long) : LanEvent
    data class FileRejected(val peerId: String, val transferId: String) : LanEvent

    /** A transfer stopped before the whole file arrived; the partial stays for the next attempt. */
    data class FileInterrupted(
        val peerId: String,
        val transferId: String,
        val name: String,
        val received: Long,
        val size: Long
    ) : LanEvent
    /** An unknown device asked to be trusted; the owner has to answer. */
    data class TrustRequested(val peerId: String, val name: String) : LanEvent
}

private class Session(
    val socket: Socket,
    val reader: FrameReader,
    val writer: FrameWriter
) {
    @Volatile
    var peerId: String = ""

    @Volatile
    var peerName: String = ""

    /** True once this session presented a token the owner granted to that device. */
    @Volatile
    var trusted: Boolean = false
}

/**
 * The direct link between two phones: a TCP server that accepts connections and outbound
 * connections to discovered peers. Text and files travel over the same framed protocol.
 */
class Lan(
    context: Context,
    private val selfId: String,
    private val selfName: () -> String
) {
    /** The version label the handshake sends. A property, so the constructor's context is visible. */
    private val appLabel: String = Identity.appLabel(context)

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val _events = MutableSharedFlow<LanEvent>(extraBufferCapacity = 128)
    val events: SharedFlow<LanEvent> = _events.asSharedFlow()

    private val sessions = ConcurrentHashMap<String, Session>()
    private val counter = AtomicLong(0)
    private var serverSocket: ServerSocket? = null
    private var acceptJob: Job? = null
    private var running = false

    var port: Int = 0
        private set

    /** Decides what to do with an incoming file. Null accepts everything. */
    @Volatile
    var filePolicy: ((peerId: String, name: String, size: Long) -> FileDecision)? = null

    /** Checks a device id and token against the trust store. */
    @Volatile
    var trustValidator: ((deviceId: String, token: String) -> Boolean)? = null

    /** Called when a device without a valid token asks to be trusted. */
    @Volatile
    var trustRequester: ((peerId: String, name: String) -> Unit)? = null

    /** RECEIPT answers that arrived while a file was being sent, keyed by transfer id. */
    private val resumeOffsets = ConcurrentHashMap<String, Long>()

    /** Where received files are written, shown in the storage settings. */
    val receivedFolder: String
        get() = incomingDir.absolutePath

    private val incomingDir: File by lazy {
        val base = context.getExternalFilesDir(null) ?: context.filesDir
        File(base, "received").apply { mkdirs() }
    }

    fun start(): Int {
        if (running) return port
        running = true
        val socket = try {
            ServerSocket(0).apply { reuseAddress = true }
        } catch (e: Exception) {
            running = false
            return 0
        }
        serverSocket = socket
        port = socket.localPort
        acceptJob = scope.launch {
            while (isActive) {
                val accepted = try {
                    socket.accept()
                } catch (e: Exception) {
                    break
                }
                launch { serve(accepted) }
            }
        }
        return port
    }

    fun stop() {
        running = false
        acceptJob?.cancel()
        acceptJob = null
        try {
            serverSocket?.close()
        } catch (e: Exception) {
            // Already closed.
        }
        serverSocket = null
        sessions.values.forEach { closeSession(it) }
        sessions.clear()
    }

    fun isConnected(peerId: String): Boolean {
        val session = sessions[peerId] ?: return false
        return !session.socket.isClosed
    }

    /** Blocking call: connect, exchange hello frames, then keep reading. Call off the main thread. */
    fun connect(peer: Peer): Boolean {
        val existing = sessions[peer.deviceId]
        if (existing != null && !existing.socket.isClosed) return true
        val socket = try {
            Socket().apply {
                connect(InetSocketAddress(peer.host, peer.port), 4000)
                tcpNoDelay = true
            }
        } catch (e: Exception) {
            return false
        }
        val session = try {
            Session(socket, FrameReader(socket.getInputStream()), FrameWriter(socket.getOutputStream()))
        } catch (e: Exception) {
            try {
                socket.close()
            } catch (ignored: Exception) {
                // Nothing else to release.
            }
            return false
        }
        if (!handshake(session, peer.deviceId)) {
            closeSession(session)
            return false
        }
        readLoop(session)
        return true
    }

    /**
     * Why a text did or did not leave the phone.
     *
     * "It failed" is not a report anyone can act on, so the reason is named: no link at all, a link
     * that is already closed, or a write that threw. The reason is logged with the keys the map
     * actually holds, which is what tells a wrong device id apart from a dead socket.
     */
    enum class SendResult { Sent, NoSession, LinkClosed, WriteFailed }

    fun sendText(peerId: String, text: String, id: String = ""): SendResult {
        val session = sessions[peerId] ?: run {
            CallLog.add("chat: no session for $peerId, known keys=" + sessions.keys.joinToString(","))
            return SendResult.NoSession
        }
        if (session.socket.isClosed || !session.socket.isConnected) {
            CallLog.add("chat: session for $peerId is closed, dropping it")
            sessions.values.remove(session)
            return SendResult.LinkClosed
        }
        return try {
            // The id comes from the message itself, so a retry after a dropped link carries the
            // same one and the other side can drop the duplicate instead of showing it twice.
            val messageId = id.ifEmpty { "m${counter.incrementAndGet()}" }
            val payload = JSONObject()
                .put("id", messageId)
                .put("text", text)
                .put("ts", System.currentTimeMillis())
                .toString()
            session.writer.write(FrameType.TEXT, payload.toByteArray(Charsets.UTF_8))
            SendResult.Sent
        } catch (e: Exception) {
            CallLog.add("chat: writing to $peerId failed: " + e.javaClass.simpleName + ": " + e.message)
            sessions.values.remove(session)
            SendResult.WriteFailed
        }
    }

    /** Sends a control frame (call signalling) over the existing link. */
    fun sendControl(peerId: String, type: FrameType, payload: JSONObject = JSONObject()): Boolean {
        val session = sessions[peerId]
        if (session == null) {
            // Silence here is what hides a call that never connects, so say it out loud.
            CallLog.add("dropped $type: no open session for $peerId")
            return false
        }
        return try {
            session.writer.write(type, payload.toString().toByteArray(Charsets.UTF_8))
            when (type) {
                FrameType.CALL_SDP, FrameType.CALL_ICE, FrameType.CALL_ACCEPT, FrameType.CALL_INVITE,
                FrameType.CALL_VIDEO, FrameType.CALL_LIMIT ->
                    CallLog.add("sent $type to $peerId (${payload.length()} bytes)")

                else -> Unit
            }
            true
        } catch (e: Exception) {
            CallLog.add("sending $type failed: ${e.message}")
            false
        }
    }

    /**
     * Sends one file, resuming from whatever the receiver says it already has.
     *
     * The first FILE_START declares zero; if the receiver answers with a RECEIPT carrying what it
     * holds, a second FILE_START declares that offset and the stream starts there. Only files over
     * [RESUMABLE_MIN_BYTES] wait for the answer, so a small send never pays the pause.
     */
    fun sendFile(peerId: String, transferId: String, file: File, displayName: String, mime: String) {
        val session = sessions[peerId] ?: return
        scope.launch {
            val total = file.length()
            try {
                resumeOffsets.remove(transferId)
                val start = JSONObject()
                    .put("id", transferId)
                    .put("name", displayName)
                    .put("size", total)
                    .put("mime", mime)
                    .put("have", 0L)
                session.writer.write(FrameType.FILE_START, start.toString().toByteArray(Charsets.UTF_8))

                var offset = 0L
                if (total > RESUMABLE_MIN_BYTES) {
                    val deadline = System.currentTimeMillis() + RESUME_WAIT_MS
                    while (System.currentTimeMillis() < deadline) {
                        val answer = resumeOffsets.remove(transferId)
                        if (answer != null) {
                            offset = clampHave(answer, total)
                            break
                        }
                        delay(25L)
                    }
                    if (offset > 0L) {
                        session.writer.write(
                            FrameType.FILE_START,
                            start.put("have", offset).toString().toByteArray(Charsets.UTF_8)
                        )
                    }
                }

                FileInputStream(file).use { input ->
                    if (offset > 0L) input.channel.position(offset)
                    val buffer = ByteArray(Wire.CHUNK_SIZE)
                    var sent = offset
                    _events.tryEmit(LanEvent.FileProgress(peerId, transferId, sent, total))
                    while (isActive) {
                        val read = input.read(buffer)
                        if (read <= 0) break
                        val chunk = buffer.copyOf(read)
                        session.writer.write(FrameType.FILE_CHUNK, chunk)
                        sent += read
                        _events.tryEmit(LanEvent.FileProgress(peerId, transferId, sent, total))
                    }
                }
                session.writer.write(FrameType.FILE_END, transferId.toByteArray(Charsets.UTF_8))
                _events.tryEmit(LanEvent.FileSent(peerId, transferId, displayName, file.absolutePath, total, mime))
            } catch (e: Exception) {
                _events.tryEmit(LanEvent.Failed(peerId, e.message ?: "send failed"))
            } finally {
                resumeOffsets.remove(transferId)
            }
        }
    }

    private fun serve(socket: Socket) {
        val session = try {
            socket.tcpNoDelay = true
            Session(socket, FrameReader(socket.getInputStream()), FrameWriter(socket.getOutputStream()))
        } catch (e: Exception) {
            return
        }
        if (handshake(session, null)) readLoop(session) else closeSession(session)
    }

    private fun handshake(session: Session, expectedId: String?): Boolean {
        val started = System.currentTimeMillis()
        try {
            val hello = JSONObject()
                .put("id", selfId)
                .put("name", selfName())
                .put("port", port)
                // Read by the desktop's device registry instead of being left blank there.
                .put("app", appLabel)
                .put("type", Identity.TYPE)
                .put("caps", JSONArray(Identity.CAPABILITIES))
            session.writer.write(FrameType.HELLO, hello.toString().toByteArray(Charsets.UTF_8))
            val frame = session.reader.read() ?: return false
            if (frame.type != FrameType.HELLO) return false
            val reply = JSONObject(frame.text())
            val peerId = reply.optString("id")
            if (peerId.isEmpty()) return false
            if (expectedId != null && peerId != expectedId) return false
            session.peerId = peerId
            session.peerName = reply.optString("name", peerId)
            val token = reply.optString("token", "")
            session.trusted = token.isNotEmpty() && trustValidator?.invoke(peerId, token) == true
        } catch (e: Exception) {
            return false
        }
        val rtt = (System.currentTimeMillis() - started).coerceAtLeast(1L)
        val previous = sessions.put(session.peerId, session)
        if (previous != null && previous !== session) closeSession(previous)
        // The device id the app discovered is not always the one the other end puts in its HELLO
        // (an older build, or a renamed device). Keeping the session reachable under both ids is
        // what stops "the other side is online" and "there is no session for it" from being true
        // at the same time.
        if (expectedId != null && expectedId != session.peerId) {
            sessions[expectedId] = session
            CallLog.add("linked session " + session.peerId + " also under " + expectedId)
        }
        _events.tryEmit(LanEvent.Connected(session.peerId, session.peerName, rtt))
        return true
    }

    private fun readLoop(session: Session) {
        scope.launch {
            var incoming: Incoming? = null
            var fileName = ""
            var filePath = ""
            var fileMime = ""
            var fileSize = 0L
            var fileId = ""
            var received = 0L
            var rejecting = false
            var awaitingDecision = false
            try {
                while (isActive) {
                    val frame = session.reader.read() ?: break
                    when (frame.type) {
                        FrameType.TEXT -> {
                            val json = JSONObject(frame.text())
                            _events.tryEmit(
                                LanEvent.TextReceived(
                                    session.peerId,
                                    json.optString("text"),
                                    json.optLong("ts", System.currentTimeMillis())
                                )
                            )
                        }

                        FrameType.FILE_START -> {
                            val json = JSONObject(frame.text())
                            fileId = json.optString("id")
                            fileName = json.optString("name", "file")
                            fileMime = json.optString("mime", "application/octet-stream")
                            fileSize = json.optLong("size", 0L)
                            val declared = json.optLong("have", 0L)
                            received = 0L
                            rejecting = false
                            incoming?.close()
                            incoming = null
                            val decision = filePolicy?.invoke(session.peerId, fileName, fileSize)
                                ?: FileDecision.Accept
                            awaitingDecision = decision == FileDecision.Ask
                            if (decision == FileDecision.Reject) {
                                rejecting = true
                                sendControl(
                                    session.peerId,
                                    FrameType.FILE_REJECT,
                                    JSONObject().put("id", fileId)
                                )
                                _events.tryEmit(LanEvent.FileDeclined(session.peerId, fileName, fileSize))
                            } else {
                                // Tell the sender what is already on disk, before anything is
                                // written. Its number is the only trustworthy offset.
                                val onDisk = partialBytes(fileName, fileSize, fileId)
                                if (onDisk > 0L && onDisk != clampHave(declared, fileSize)) {
                                    sendControl(
                                        session.peerId,
                                        FrameType.RECEIPT,
                                        JSONObject().put("id", fileId).put("have", onDisk)
                                    )
                                }
                                incoming = Incoming(fileId, fileName, fileSize, fileMime, declared)
                            }
                        }

                        FrameType.FILE_CHUNK -> {
                            val current = incoming
                            if (current != null) {
                                current.write(frame.payload)
                                received = current.received
                                _events.tryEmit(LanEvent.FileProgress(session.peerId, fileId, received, fileSize))
                            }
                        }

                        FrameType.FILE_END -> {
                            val current = incoming
                            incoming = null
                            if (rejecting) {
                                rejecting = false
                            } else if (current != null) {
                                val finished = current.finish()
                                if (finished != null) {
                                    filePath = finished
                                    _events.tryEmit(
                                        LanEvent.FileReceived(
                                            session.peerId,
                                            fileId,
                                            fileName,
                                            finished,
                                            current.received,
                                            fileMime,
                                            pending = awaitingDecision
                                        )
                                    )
                                } else {
                                    _events.tryEmit(
                                        LanEvent.FileInterrupted(
                                            session.peerId,
                                            fileId,
                                            fileName,
                                            current.received,
                                            fileSize
                                        )
                                    )
                                }
                            }
                        }

                        FrameType.CALL_INVITE -> {
                            val json = JSONObject(frame.text())
                            _events.tryEmit(
                                LanEvent.CallInvite(
                                    session.peerId,
                                    json.optInt("port", 0),
                                    json.optBoolean("video", false),
                                    json.optString("avatar", "")
                                )
                            )
                        }

                        FrameType.CALL_SDP -> {
                            val json = JSONObject(frame.text())
                            _events.tryEmit(
                                LanEvent.CallSdp(
                                    session.peerId,
                                    json.optString("type", "offer"),
                                    json.optString("sdp")
                                )
                            )
                        }

                        FrameType.CALL_ICE -> {
                            val json = JSONObject(frame.text())
                            _events.tryEmit(
                                LanEvent.CallIce(
                                    session.peerId,
                                    json.optString("mid"),
                                    json.optInt("index", 0),
                                    json.optString("candidate")
                                )
                            )
                        }

                        FrameType.CALL_VIDEO -> {
                            val json = JSONObject(frame.text())
                            _events.tryEmit(
                                LanEvent.CallVideo(session.peerId, json.optBoolean("on", true))
                            )
                        }

                        FrameType.CALL_ACCEPT -> {
                            val json = JSONObject(frame.text())
                            _events.tryEmit(LanEvent.CallAccepted(session.peerId, json.optInt("port", 0)))
                        }

                        FrameType.CALL_DECLINE -> _events.tryEmit(LanEvent.CallDeclined(session.peerId))

                        FrameType.FILE_REJECT -> {
                            val json = JSONObject(frame.text())
                            _events.tryEmit(
                                LanEvent.FileRejected(session.peerId, json.optString("id"))
                            )
                        }

                        FrameType.CALL_END -> _events.tryEmit(LanEvent.CallEnded(session.peerId))

                        FrameType.CALL_LIMIT -> _events.tryEmit(LanEvent.CallLimitReached(session.peerId))

                        FrameType.TRUST_REQUEST -> {
                            val json = JSONObject(frame.text())
                            val name = json.optString("name", session.peerName)
                            val token = json.optString("token", "")
                            if (token.isNotEmpty() && trustValidator?.invoke(session.peerId, token) == true) {
                                session.trusted = true
                                sendTrust(session.peerId, true, token)
                            } else {
                                _events.tryEmit(LanEvent.TrustRequested(session.peerId, name))
                                trustRequester?.invoke(session.peerId, name)
                            }
                        }

                        FrameType.LIST_DIR -> sendListing(
                            session,
                            JSONObject(frame.text()).optString("path", "")
                        )

                        FrameType.PULL -> pullFile(
                            session,
                            JSONObject(frame.text()).optString("path", "")
                        )

                        FrameType.RECEIPT -> {
                            val json = JSONObject(frame.text())
                            val answer = json.optString("id")
                            if (answer.isNotEmpty()) resumeOffsets[answer] = json.optLong("have", 0L)
                        }

                        FrameType.HELLO, FrameType.BYE,
                        FrameType.TRUST_REPLY, FrameType.LIST_RESULT -> Unit
                    }
                }
            } catch (e: Exception) {
                // Connection dropped; the finally block reports it.
            } finally {
                incoming?.close()
                incoming = null
                sessions.values.removeAll { it === session }
                _events.tryEmit(LanEvent.Disconnected(session.peerId))
                closeSession(session)
            }
        }
    }

    /** Answers a trust request: the token only when the owner approved. */
    fun sendTrust(peerId: String, granted: Boolean, token: String?) {
        val payload = JSONObject().put("granted", granted)
        if (granted && token != null) payload.put("token", token)
        sendControl(peerId, FrameType.TRUST_REPLY, payload)
        if (granted) sessions[peerId]?.trusted = true
    }

    /**
     * What a trusted device may browse and pull.
     *
     * The app sets this once it knows the owner's folders: the shared folders plus the folder the
     * app receives into, in one tree. Without it the link still works and serves only the received
     * folder, which is what an older build did.
     */
    var storageProvider: (() -> Storage)? = null

    private fun storage(): Storage = storageProvider?.invoke() ?: FileStorage(incomingDir)

    /** True when the device on this link presented a token the owner granted. */
    fun isTrustedDevice(peerId: String): Boolean = sessions[peerId]?.trusted == true

    private fun sendListing(session: Session, path: String) {
        val reply = JSONObject().put("path", path)
        val entries = JSONArray()
        reply.put("entries", entries)
        if (!session.trusted) {
            reply.put("error", "untrusted")
        } else if (climbs(path)) {
            reply.put("error", "outside")
        } else {
            val listing = runCatching { storage().list(SafPath.segments(path)) }.getOrNull()
            if (listing == null) {
                reply.put("error", "not_found")
            } else {
                listing
                    .sortedWith(compareBy({ !it.directory }, { it.name.lowercase() }))
                    .forEach { item ->
                        entries.put(
                            JSONObject()
                                .put("name", item.name)
                                .put("dir", item.directory)
                                .put("size", if (item.directory) 0L else item.size)
                                .put("mtime", item.modified)
                        )
                    }
            }
        }
        try {
            session.writer.write(FrameType.LIST_RESULT, reply.toString().toByteArray(Charsets.UTF_8))
        } catch (e: Exception) {
            // The link went away mid-answer.
        }
    }

    /** Streams one file to a trusted device over the same frames a normal send uses. */
    private fun pullFile(session: Session, path: String) {
        fun refuse(error: String) {
            try {
                session.writer.write(
                    FrameType.FILE_REJECT,
                    JSONObject().put("path", path).put("error", error)
                        .toString().toByteArray(Charsets.UTF_8)
                )
            } catch (e: Exception) {
                // Nothing to report to.
            }
        }
        if (!session.trusted) return refuse("untrusted")
        if (climbs(path)) return refuse("outside")
        val segments = SafPath.segments(path)
        val store = storage()
        val entry = runCatching { store.stat(segments) }.getOrNull() ?: return refuse("not_found")
        if (entry.directory) return refuse("not_found")
        val id = "p${counter.incrementAndGet()}"
        val name = entry.name
        val size = entry.size
        val mime = guessMime(name)
        val peerId = session.peerId
        val shownPath = "/" + segments.joinToString("/")
        scope.launch {
            try {
                val start = JSONObject()
                    .put("id", id)
                    .put("name", name)
                    .put("size", size)
                    .put("mime", mime)
                session.writer.write(FrameType.FILE_START, start.toString().toByteArray(Charsets.UTF_8))

                // A pull is the same handshake as a push, only the other way round: the first
                // FILE_START declares zero, the laptop answers with what it already holds of this
                // file, and a second FILE_START declares that offset before the bytes start. An
                // interrupted pull of a big file then carries on instead of starting again.
                var offset = 0L
                if (size > RESUMABLE_MIN_BYTES) {
                    val deadline = System.currentTimeMillis() + RESUME_WAIT_MS
                    while (System.currentTimeMillis() < deadline) {
                        val answer = resumeOffsets.remove(id)
                        if (answer != null) {
                            offset = clampHave(answer, size)
                            break
                        }
                        delay(25L)
                    }
                    if (offset > 0L) {
                        session.writer.write(
                            FrameType.FILE_START,
                            start.put("have", offset).toString().toByteArray(Charsets.UTF_8)
                        )
                    }
                }

                val opened = store.openRead(segments) ?: return@launch refuse("not_found")
                opened.use { input ->
                    // Skipping through a stream that may be a SAF document: read past the part the
                    // laptop already has rather than trusting skip() to jump.
                    var toSkip = offset
                    val buffer = ByteArray(Wire.CHUNK_SIZE)
                    while (toSkip > 0L && isActive) {
                        val read = input.read(buffer, 0, minOf(buffer.size.toLong(), toSkip).toInt())
                        if (read <= 0) break
                        toSkip -= read
                    }
                    while (isActive) {
                        val read = input.read(buffer)
                        if (read <= 0) break
                        session.writer.write(FrameType.FILE_CHUNK, buffer.copyOf(read))
                    }
                }
                session.writer.write(FrameType.FILE_END, id.toByteArray(Charsets.UTF_8))
                _events.tryEmit(LanEvent.FileSent(peerId, id, name, shownPath, size, mime))
            } catch (e: Exception) {
                refuse("failed")
            }
        }
    }

    /**
     * Whether a client's path tries to climb out of the shared tree.
     *
     * Climbing is clamped to the root everywhere else, which is safe; here it is refused outright
     * instead, so the other side is told the path was wrong rather than silently handed the root.
     */
    private fun climbs(path: String): Boolean =
        path.split('/').any { it == ".." } || path.split('\\').any { it == ".." }

    private fun guessMime(name: String): String {
        return when (name.substringAfterLast('.', "").lowercase()) {
            "jpg", "jpeg" -> "image/jpeg"
            "png" -> "image/png"
            "gif" -> "image/gif"
            "mp4" -> "video/mp4"
            "mp3" -> "audio/mpeg"
            "pdf" -> "application/pdf"
            "txt" -> "text/plain"
            "zip" -> "application/zip"
            else -> "application/octet-stream"
        }
    }

    private fun closeSession(session: Session) {
        try {
            session.socket.close()
        } catch (e: Exception) {
            // Already closed.
        }
    }

    /** The bytes this receiver really has for the file that just arrived, or zero. */
    private fun partialBytes(name: String, size: Long, id: String): Long {
        val part = File(incomingDir, safeName(name) + PART_SUFFIX)
        if (!part.exists()) return 0L
        val record = File(incomingDir, safeName(name) + PART_SUFFIX + ".json")
        val json = runCatching { JSONObject(record.readText()) }.getOrNull() ?: return 0L
        val matches = partialMatches(
            recordId = json.optString("id").takeIf { it.isNotEmpty() },
            recordName = json.optString("name").takeIf { it.isNotEmpty() },
            recordSize = json.optLong("size", -1L),
            id = id,
            name = name,
            size = size
        )
        if (!matches) return 0L
        return clampHave(part.length(), size)
    }

    /** A finished file never overwrites one already received. */
    private fun uniqueTarget(name: String): File {
        val base = safeName(name)
        var target = File(incomingDir, base)
        if (!target.exists()) return target
        val dot = base.lastIndexOf('.')
        val stem = if (dot > 0) base.substring(0, dot) else base
        val extension = if (dot > 0) base.substring(dot) else ""
        var index = 2
        while (target.exists() && index < 1000) {
            target = File(incomingDir, "$stem ($index)$extension")
            index++
        }
        return target
    }

    /**
     * One file arriving: its partial on disk, its record, and where the stream should land.
     *
     * The cut to the declared offset happens at the first chunk, not at FILE_START: the sender's
     * first FILE_START always declares zero, and cutting then would destroy the very partial the
     * resume exists for.
     */
    private inner class Incoming(
        private val id: String,
        private val name: String,
        private val size: Long,
        private val mime: String,
        private val declaredHave: Long
    ) {
        private val part = File(incomingDir, safeName(name) + PART_SUFFIX)
        private val record = File(incomingDir, safeName(name) + PART_SUFFIX + ".json")
        private var handle: RandomAccessFile? = null
        private var skip = 0L

        var received = 0L
            private set

        fun write(payload: ByteArray) {
            open()
            val out = handle ?: return
            var offset = 0
            if (skip > 0L) {
                val dropped = minOf(skip, payload.size.toLong()).toInt()
                skip -= dropped
                offset = dropped
                if (offset >= payload.size) return
            }
            out.write(payload, offset, payload.size - offset)
            received += (payload.size - offset)
        }

        /** Renames a finished file, or keeps the partial and returns null. */
        fun finish(): String? {
            open()
            runCatching { handle?.fd?.sync() }
            close()
            if (!transferComplete(received, size)) {
                writeRecord()
                return null
            }
            val target = uniqueTarget(name)
            return if (part.renameTo(target)) {
                record.delete()
                target.absolutePath
            } else {
                writeRecord()
                null
            }
        }

        fun close() {
            runCatching { handle?.close() }
            handle = null
        }

        private fun open() {
            if (handle != null) return
            val onDisk = if (part.exists()) part.length() else 0L
            val plan = resumePlan(declaredHave, onDisk, size)
            val opened = RandomAccessFile(part, "rw")
            opened.setLength(plan.startAt)
            opened.seek(plan.startAt)
            handle = opened
            skip = plan.skipIncoming
            received = plan.startAt
            writeRecord()
        }

        private fun writeRecord() {
            runCatching {
                record.writeText(
                    JSONObject()
                        .put("name", name)
                        .put("size", size)
                        .put("bytes", received)
                        .put("id", id)
                        .put("mime", mime)
                        .put("updated", System.currentTimeMillis())
                        .toString()
                )
            }
        }
    }

    private companion object {
        const val PART_SUFFIX = ".part"

    }

    private fun safeName(name: String): String {
        val cleaned = name.replace(Regex("[\\\\/:*?\"<>|\\s]+"), "_").trim()
        val fallback = if (cleaned.isEmpty()) "file" else cleaned
        return fallback.take(60)
    }
}
