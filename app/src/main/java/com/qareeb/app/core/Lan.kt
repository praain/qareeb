package com.qareeb.app.core

import android.content.Context
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.io.File
import java.io.FileInputStream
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
    data class CallInvite(val peerId: String, val udpPort: Int, val video: Boolean = false) : LanEvent
    data class CallSdp(val peerId: String, val type: String, val sdp: String) : LanEvent
    data class CallIce(val peerId: String, val sdpMid: String, val sdpMLineIndex: Int, val candidate: String) : LanEvent
    data class CallAccepted(val peerId: String, val udpPort: Int) : LanEvent
    data class CallDeclined(val peerId: String) : LanEvent
    data class CallEnded(val peerId: String) : LanEvent
    data class FileDeclined(val peerId: String, val name: String, val size: Long) : LanEvent
    data class FileRejected(val peerId: String, val transferId: String) : LanEvent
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

    fun sendText(peerId: String, text: String): Boolean {
        val session = sessions[peerId] ?: return false
        return try {
            val id = "m${counter.incrementAndGet()}"
            val payload = JSONObject()
                .put("id", id)
                .put("text", text)
                .put("ts", System.currentTimeMillis())
                .toString()
            session.writer.write(FrameType.TEXT, payload.toByteArray(Charsets.UTF_8))
            true
        } catch (e: Exception) {
            false
        }
    }

    /** Sends a control frame (call signalling) over the existing link. */
    fun sendControl(peerId: String, type: FrameType, payload: JSONObject = JSONObject()): Boolean {
        val session = sessions[peerId] ?: return false
        return try {
            session.writer.write(type, payload.toString().toByteArray(Charsets.UTF_8))
            true
        } catch (e: Exception) {
            false
        }
    }

    fun sendFile(peerId: String, transferId: String, file: File, displayName: String, mime: String) {
        val session = sessions[peerId] ?: return
        scope.launch {
            val total = file.length()
            try {
                val start = JSONObject()
                    .put("id", transferId)
                    .put("name", displayName)
                    .put("size", total)
                    .put("mime", mime)
                session.writer.write(FrameType.FILE_START, start.toString().toByteArray(Charsets.UTF_8))
                FileInputStream(file).use { input ->
                    val buffer = ByteArray(Wire.CHUNK_SIZE)
                    var sent = 0L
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
            session.writer.write(FrameType.HELLO, hello.toString().toByteArray(Charsets.UTF_8))
            val frame = session.reader.read() ?: return false
            if (frame.type != FrameType.HELLO) return false
            val reply = JSONObject(frame.text())
            val peerId = reply.optString("id")
            if (peerId.isEmpty()) return false
            if (expectedId != null && peerId != expectedId) return false
            session.peerId = peerId
            session.peerName = reply.optString("name", peerId)
        } catch (e: Exception) {
            return false
        }
        val rtt = (System.currentTimeMillis() - started).coerceAtLeast(1L)
        val previous = sessions.put(session.peerId, session)
        if (previous != null && previous !== session) closeSession(previous)
        _events.tryEmit(LanEvent.Connected(session.peerId, session.peerName, rtt))
        return true
    }

    private fun readLoop(session: Session) {
        scope.launch {
            var fileOut: FileOutputStream? = null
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
                            received = 0L
                            rejecting = false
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
                                val target =
                                    File(incomingDir, "${System.currentTimeMillis()}-${safeName(fileName)}")
                                filePath = target.absolutePath
                                fileOut = FileOutputStream(target)
                            }
                        }

                        FrameType.FILE_CHUNK -> {
                            val out = fileOut
                            if (out != null) {
                                out.write(frame.payload)
                                received += frame.payload.size
                                _events.tryEmit(LanEvent.FileProgress(session.peerId, fileId, received, fileSize))
                            }
                        }

                        FrameType.FILE_END -> {
                            try {
                                fileOut?.flush()
                                fileOut?.close()
                            } catch (e: Exception) {
                                // The write already failed; the receipt below still reports the file.
                            }
                            fileOut = null
                            if (rejecting) {
                                rejecting = false
                            } else _events.tryEmit(
                                LanEvent.FileReceived(
                                    session.peerId,
                                    fileId,
                                    fileName,
                                    filePath,
                                    received,
                                    fileMime,
                                    pending = awaitingDecision
                                )
                            )
                        }

                        FrameType.CALL_INVITE -> {
                            val json = JSONObject(frame.text())
                            _events.tryEmit(
                                LanEvent.CallInvite(
                                    session.peerId,
                                    json.optInt("port", 0),
                                    json.optBoolean("video", false)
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

                        FrameType.HELLO, FrameType.BYE, FrameType.RECEIPT -> Unit
                    }
                }
            } catch (e: Exception) {
                // Connection dropped; the finally block reports it.
            } finally {
                try {
                    fileOut?.close()
                } catch (e: Exception) {
                    // Nothing left to close.
                }
                sessions.remove(session.peerId, session)
                _events.tryEmit(LanEvent.Disconnected(session.peerId))
                closeSession(session)
            }
        }
    }

    private fun closeSession(session: Session) {
        try {
            session.socket.close()
        } catch (e: Exception) {
            // Already closed.
        }
    }

    private fun safeName(name: String): String {
        val cleaned = name.replace(Regex("[\\\\/:*?\"<>|\\s]+"), "_").trim()
        val fallback = if (cleaned.isEmpty()) "file" else cleaned
        return fallback.take(60)
    }
}
