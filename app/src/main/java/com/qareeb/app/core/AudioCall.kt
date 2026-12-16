package com.qareeb.app.core

import android.annotation.SuppressLint
import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.AudioTrack
import android.media.MediaRecorder
import android.media.audiofx.AcousticEchoCanceler
import android.media.audiofx.NoiseSuppressor
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.util.ArrayDeque
import java.util.concurrent.atomic.AtomicBoolean

/**
 * A direct voice call between two phones on the same network.
 *
 * Audio is captured with the voice communication source, so the platform applies the call audio
 * path, and AcousticEchoCanceler / NoiseSuppressor are enabled on the capture session when the
 * device offers them. Packets go straight to the peer over UDP: nothing is relayed, and no server
 * outside the local network is involved.
 *
 * Latency choices:
 *  - 20 ms frames of 16 kHz 16-bit PCM (640 bytes). PCM has no codec delay at all, which matters
 *    more for call quality on a LAN than the bandwidth saving a codec would bring (about 256 kbit/s).
 *  - A jitter buffer that plays a frame as soon as two are queued and never holds more than four,
 *    so it adds roughly 20-40 ms and drops the oldest audio rather than growing the delay.
 */
class AudioCall(private val remoteHost: String) {

    companion object {
        const val SAMPLE_RATE = 16_000
        const val FRAME_MS = 20
        const val FRAME_SAMPLES = SAMPLE_RATE * FRAME_MS / 1000
        const val FRAME_BYTES = FRAME_SAMPLES * 2
        const val HEADER_BYTES = 8
        const val JITTER_TARGET = 2
        const val JITTER_MAX = 4
    }

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val running = AtomicBoolean(false)
    private val muted = AtomicBoolean(false)

    private var socket: DatagramSocket? = null
    private var record: AudioRecord? = null
    private var track: AudioTrack? = null
    private var echoCanceler: AcousticEchoCanceler? = null
    private var noiseSuppressor: NoiseSuppressor? = null

    var localPort: Int = 0
        private set

    /** Binds the UDP socket so the peer can be told where to send audio. */
    fun open(): Int {
        if (socket != null) return localPort
        val bound = try {
            DatagramSocket()
        } catch (e: Exception) {
            return 0
        }
        socket = bound
        localPort = bound.localPort
        return localPort
    }

    fun setMuted(value: Boolean) {
        muted.set(value)
    }

    @SuppressLint("MissingPermission")
    fun begin(remotePort: Int): Boolean {
        if (running.get()) return true
        val bound = socket ?: return false
        if (remotePort <= 0) return false

        val minBuffer = AudioRecord.getMinBufferSize(
            SAMPLE_RATE,
            AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT
        )
        if (minBuffer <= 0) return false

        val recorder = try {
            AudioRecord(
                MediaRecorder.AudioSource.VOICE_COMMUNICATION,
                SAMPLE_RATE,
                AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT,
                maxOf(minBuffer, FRAME_BYTES * 8)
            )
        } catch (e: Exception) {
            return false
        }
        if (recorder.state != AudioRecord.STATE_INITIALIZED) {
            recorder.release()
            return false
        }
        record = recorder

        try {
            if (AcousticEchoCanceler.isAvailable()) {
                echoCanceler = AcousticEchoCanceler.create(recorder.audioSessionId)?.apply {
                    enabled = true
                }
            }
            if (NoiseSuppressor.isAvailable()) {
                noiseSuppressor = NoiseSuppressor.create(recorder.audioSessionId)?.apply {
                    enabled = true
                }
            }
        } catch (e: Exception) {
            // Some devices refuse the effect; the call still works without it.
        }

        val player = try {
            AudioTrack.Builder()
                .setAudioAttributes(
                    AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                        .build()
                )
                .setAudioFormat(
                    AudioFormat.Builder()
                        .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                        .setSampleRate(SAMPLE_RATE)
                        .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                        .build()
                )
                .setTransferMode(AudioTrack.MODE_STREAM)
                .setBufferSizeInBytes(FRAME_BYTES * 6)
                .setPerformanceMode(AudioTrack.PERFORMANCE_MODE_LOW_LATENCY)
                .build()
        } catch (e: Exception) {
            recorder.release()
            record = null
            return false
        }
        track = player

        try {
            recorder.startRecording()
            player.play()
        } catch (e: Exception) {
            stop()
            return false
        }

        running.set(true)
        scope.launch { sendLoop(recorder, bound, remotePort) }
        scope.launch { receiveLoop(bound, player) }
        return true
    }

    fun stop() {
        running.set(false)
        try {
            record?.stop()
        } catch (e: Exception) {
            // Already stopped.
        }
        try {
            record?.release()
        } catch (e: Exception) {
            // Already released.
        }
        record = null
        try {
            track?.stop()
        } catch (e: Exception) {
            // Already stopped.
        }
        try {
            track?.release()
        } catch (e: Exception) {
            // Already released.
        }
        track = null
        try {
            echoCanceler?.release()
        } catch (e: Exception) {
            // Not available on this device.
        }
        echoCanceler = null
        try {
            noiseSuppressor?.release()
        } catch (e: Exception) {
            // Not available on this device.
        }
        noiseSuppressor = null
        try {
            socket?.close()
        } catch (e: Exception) {
            // Already closed.
        }
        socket = null
        scope.cancel()
    }

    private suspend fun sendLoop(recorder: AudioRecord, bound: DatagramSocket, remotePort: Int) {
        val target = try {
            InetAddress.getByName(remoteHost)
        } catch (e: Exception) {
            return
        }
        val frame = ByteArray(FRAME_BYTES)
        val packetBytes = ByteArray(HEADER_BYTES + FRAME_BYTES)
        var sequence = 0
        while (running.get() && currentCoroutineContext().isActive) {
            var filled = 0
            while (filled < FRAME_BYTES && running.get()) {
                val read = recorder.read(frame, filled, FRAME_BYTES - filled)
                if (read <= 0) break
                filled += read
            }
            if (filled < FRAME_BYTES) continue
            if (muted.get()) {
                java.util.Arrays.fill(frame, 0.toByte())
            }
            val stamp = System.currentTimeMillis()
            packetBytes[0] = (sequence ushr 24).toByte()
            packetBytes[1] = (sequence ushr 16).toByte()
            packetBytes[2] = (sequence ushr 8).toByte()
            packetBytes[3] = sequence.toByte()
            packetBytes[4] = (stamp ushr 24).toByte()
            packetBytes[5] = (stamp ushr 16).toByte()
            packetBytes[6] = (stamp ushr 8).toByte()
            packetBytes[7] = stamp.toByte()
            System.arraycopy(frame, 0, packetBytes, HEADER_BYTES, FRAME_BYTES)
            try {
                bound.send(DatagramPacket(packetBytes, packetBytes.size, target, remotePort))
            } catch (e: Exception) {
                // A dropped packet is better than a stalled call.
            }
            sequence++
        }
    }

    private suspend fun receiveLoop(bound: DatagramSocket, player: AudioTrack) {
        val buffer = ByteArray(HEADER_BYTES + FRAME_BYTES)
        val jitter = ArrayDeque<ByteArray>()
        while (running.get() && currentCoroutineContext().isActive) {
            val packet = DatagramPacket(buffer, buffer.size)
            try {
                bound.receive(packet)
            } catch (e: Exception) {
                return
            }
            if (packet.length != HEADER_BYTES + FRAME_BYTES) continue
            jitter.addLast(buffer.copyOfRange(HEADER_BYTES, packet.length))
            if (jitter.size > JITTER_MAX) jitter.removeFirst()
            if (jitter.size >= JITTER_TARGET) {
                val frame = jitter.removeFirst()
                try {
                    player.write(frame, 0, frame.size)
                } catch (e: Exception) {
                    return
                }
            }
        }
    }
}
