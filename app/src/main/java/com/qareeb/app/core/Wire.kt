package com.qareeb.app.core

import java.io.DataInputStream
import java.io.EOFException
import java.io.IOException
import java.io.InputStream
import java.io.OutputStream

/**
 * Qareeb wire protocol, version 1.
 *
 * Every frame on the TCP stream has a fixed 10 byte header followed by its payload:
 *
 *   0..3   magic "QRB1"
 *   4      frame type
 *   5      flags (reserved: the encryption layer will mark sealed frames here)
 *   6..9   payload length, big endian
 *   10..   payload
 *
 * Text frames and file metadata carry a small JSON object; file chunks carry raw bytes.
 * Because every frame is length prefixed, an authenticated-encryption layer can later wrap
 * one frame at a time without changing the framing, and a resumable transfer only needs a
 * new frame type that reports how many bytes of a file the receiver already holds.
 */
object Wire {
    val MAGIC = byteArrayOf(0x51, 0x52, 0x42, 0x31)

    const val MAX_PAYLOAD = 1024 * 1024
    const val CHUNK_SIZE = 32 * 1024

    /** Bonjour/mDNS service type advertised on the local network. */
    const val SERVICE_TYPE = "_qareeb._tcp."

    /** UDP port used by the broadcast beacon that backs up mDNS discovery. */
    const val BEACON_PORT = 47821

    /** Fixed header size in bytes. */
    const val HEADER_SIZE = 10
}

enum class FrameType(val code: Int) {
    HELLO(1),
    TEXT(2),
    FILE_START(3),
    FILE_CHUNK(4),
    FILE_END(5),
    RECEIPT(6),
    BYE(7),
    CALL_INVITE(8),
    CALL_ACCEPT(9),
    CALL_DECLINE(10),
    CALL_END(11),
    FILE_REJECT(12),
    CALL_SDP(13),
    CALL_ICE(14),

    /** A device asking to be trusted for silent file access: {"id", "name"}. */
    TRUST_REQUEST(15),

    /** The phone's answer: {"granted": true, "token": "<32 hex>"} or {"granted": false}. */
    TRUST_REPLY(16),

    /** Trusted device asks for a folder listing: {"path": "relative/path"}. */
    LIST_DIR(17),

    /** The answer: {"path", "entries": [{"name","dir","size","mtime"}], "error"?}. */
    LIST_RESULT(18),

    /** Trusted device asks for one file: {"path": "relative/path"}. The reply is the usual
     *  FILE_START / FILE_CHUNK / FILE_END stream, or FILE_REJECT with an "error". */
    PULL(19),

    /** A live call turning into video or back: {"on": true}. */
    CALL_VIDEO(20),

    /** The call hit its one and a half hour limit and was ended by the app, not by the network. */
    CALL_LIMIT(21);

    companion object {
        fun fromCode(code: Int): FrameType? = entries.firstOrNull { it.code == code }
    }
}

class Frame(val type: FrameType, val payload: ByteArray) {
    fun text(): String = String(payload, Charsets.UTF_8)
}

/** Writes frames to one socket. Safe to call from several coroutines. */
class FrameWriter(private val out: OutputStream) {
    private val lock = Any()

    fun write(type: FrameType, payload: ByteArray = ByteArray(0)) {
        synchronized(lock) {
            val header = ByteArray(Wire.HEADER_SIZE)
            System.arraycopy(Wire.MAGIC, 0, header, 0, 4)
            header[4] = type.code.toByte()
            header[5] = 0
            val size = payload.size
            header[6] = (size ushr 24).toByte()
            header[7] = (size ushr 16).toByte()
            header[8] = (size ushr 8).toByte()
            header[9] = size.toByte()
            out.write(header)
            if (size > 0) out.write(payload)
            out.flush()
        }
    }
}

/** Reads frames from one socket. Returns null when the peer closes the stream. */
class FrameReader(input: InputStream) {
    private val stream = DataInputStream(input)
    private val header = ByteArray(Wire.HEADER_SIZE)

    fun read(): Frame? {
        // A frame type this build does not know is skipped whole, not treated as a broken link:
        // an older phone must keep talking to a newer desktop that added a command, and the
        // length in the header is enough to step over it.
        while (true) {
            try {
                stream.readFully(header)
            } catch (e: EOFException) {
                return null
            }
            if (header[0] != Wire.MAGIC[0] || header[1] != Wire.MAGIC[1] ||
                header[2] != Wire.MAGIC[2] || header[3] != Wire.MAGIC[3]
            ) {
                throw IOException("Not a Qareeb stream")
            }
            val length = ((header[6].toInt() and 0xFF) shl 24) or
                ((header[7].toInt() and 0xFF) shl 16) or
                ((header[8].toInt() and 0xFF) shl 8) or
                (header[9].toInt() and 0xFF)
            if (length < 0 || length > Wire.MAX_PAYLOAD) {
                throw IOException("Frame too large")
            }
            val type = FrameType.fromCode(header[4].toInt() and 0xFF)
            val payload = ByteArray(length)
            if (length > 0) stream.readFully(payload)
            if (type == null) continue
            return Frame(type, payload)
        }
    }
}
