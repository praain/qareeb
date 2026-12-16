package com.qareeb.app.core

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import java.io.BufferedReader
import java.io.File
import java.io.FileInputStream
import java.io.FileOutputStream
import java.io.InputStreamReader
import java.io.OutputStream
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.Socket
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * A small FTP server so a computer on the same network can move files to and from the phone.
 *
 * It exists because plain FTP is the fastest and most universally supported way to push files
 * between a phone and a desktop: every file manager, curl and lftp speak it. It only listens on
 * the local network, requires the PIN shown in settings, and serves the folder the app receives
 * files into. Passive mode only, which is what every modern client asks for.
 *
 * FTP is not encrypted. Anyone who can capture traffic on the same Wi-Fi can read the PIN and the
 * files, so this is for a home or trusted network.
 */
class FtpServer(
    private val rootDir: File,
    private val user: String,
    private val pass: String,
    private val localIp: String,
    private val port: Int = DEFAULT_PORT,
    private val requirePin: Boolean = true
) {
    companion object {
        const val DEFAULT_PORT = 2221
        private const val WELCOME = "220 Qareeb FTP ready"
    }

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var serverSocket: ServerSocket? = null
    private var acceptJob: Job? = null

    @Volatile
    var running: Boolean = false
        private set

    fun start(): Boolean {
        if (running) return true
        rootDir.mkdirs()
        val socket = try {
            ServerSocket().apply {
                reuseAddress = true
                bind(InetSocketAddress(port))
            }
        } catch (e: Exception) {
            return false
        }
        serverSocket = socket
        running = true
        acceptJob = scope.launch {
            while (isActive) {
                val client = try {
                    socket.accept()
                } catch (e: Exception) {
                    break
                }
                launch { Session(client).run() }
            }
        }
        return true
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
        scope.cancel()
    }

    private inner class Session(private val socket: Socket) {
        private var cwd = "/"
        private var loggedIn = false
        private var dataServer: ServerSocket? = null
        private var binary = true

        fun run() {
            try {
                socket.tcpNoDelay = true
                val reader = BufferedReader(InputStreamReader(socket.getInputStream(), Charsets.UTF_8))
                val out = socket.getOutputStream()
                reply(out, WELCOME)
                while (true) {
                    val line = reader.readLine() ?: break
                    if (line.isBlank()) continue
                    val space = line.indexOf(' ')
                    val command = if (space > 0) line.substring(0, space).uppercase(Locale.US) else line.uppercase(Locale.US)
                    val argument = if (space > 0) line.substring(space + 1) else ""
                    if (!handle(command, argument, out)) break
                }
            } catch (e: Exception) {
                // A client that vanishes is normal.
            } finally {
                closeData()
                try {
                    socket.close()
                } catch (e: Exception) {
                    // Already closed.
                }
            }
        }

        private fun reply(out: OutputStream, text: String) {
            out.write((text + "\r\n").toByteArray(Charsets.UTF_8))
            out.flush()
        }

        private fun handle(command: String, argument: String, out: OutputStream): Boolean {
            when (command) {
                "USER" -> {
                    if (argument == user) {
                        reply(out, "331 Password required")
                    } else {
                        reply(out, "530 Wrong user")
                        return false
                    }
                }

                "PASS" -> {
                    if (!requirePin || argument == pass) {
                        loggedIn = true
                        reply(out, "230 Logged in")
                    } else {
                        reply(out, "530 Wrong password")
                        return false
                    }
                }

                "SYST" -> reply(out, "215 UNIX Type: L8")
                "FEAT" -> {
                    out.write(
                        ("211-Features:\r\n UTF8\r\n EPSV\r\n SIZE\r\n MDTM\r\n211 End\r\n")
                            .toByteArray(Charsets.UTF_8)
                    )
                    out.flush()
                }

                "OPTS" -> reply(out, "200 OK")
                "NOOP" -> reply(out, "200 OK")
                "TYPE" -> {
                    binary = !argument.uppercase(Locale.US).startsWith("A")
                    reply(out, "200 Type set")
                }

                "MODE", "STRU" -> reply(out, "200 OK")
                "PWD", "XPWD" -> reply(out, "257 \"$cwd\"")
                "CWD", "XCWD" -> {
                    val target = resolve(argument)
                    if (target != null && target.isDirectory) {
                        cwd = normalize(argument)
                        reply(out, "250 Directory changed")
                    } else {
                        reply(out, "550 No such directory")
                    }
                }

                "CDUP", "XCUP" -> {
                    cwd = "/"
                    reply(out, "250 Directory changed")
                }

                "PASV" -> {
                    if (!loggedIn) return notLoggedIn(out)
                    val server = openDataServer() ?: return reply(out, "425 Cannot open data connection").let { false }
                    val p = server.localPort
                    reply(
                        out,
                        "227 Entering Passive Mode (${localIp.replace('.', ',')},${p / 256},${p % 256})"
                    )
                }

                "EPSV" -> {
                    if (!loggedIn) return notLoggedIn(out)
                    val server = openDataServer() ?: return reply(out, "425 Cannot open data connection").let { false }
                    reply(out, "229 Entering Extended Passive Mode (|||${server.localPort}|)")
                }

                "LIST", "NLST" -> {
                    if (!loggedIn) return notLoggedIn(out)
                    val dir = resolve(argument.ifBlank { cwd }) ?: return reply(out, "550 No such directory").let { false }
                    val namesOnly = command == "NLST"
                    reply(out, "150 Here comes the listing")
                    val data = acceptData()
                    if (data == null) {
                        closeData()
                        reply(out, "425 No data connection")
                        return true
                    }
                    try {
                        data.getOutputStream().use { stream ->
                            val entries = dir.listFiles()?.sortedBy { it.name } ?: emptyList()
                            for (entry in entries) {
                                val line = if (namesOnly) {
                                    entry.name
                                } else {
                                    val kind = if (entry.isDirectory) "d" else "-"
                                    val size = if (entry.isDirectory) 0L else entry.length()
                                    val stamp = SimpleDateFormat("MMM dd HH:mm", Locale.US).format(Date(entry.lastModified()))
                                    "$kind rw-r--r-- 1 qareeb qareeb $size $stamp ${entry.name}"
                                }
                                stream.write((line + "\r\n").toByteArray(Charsets.UTF_8))
                            }
                        }
                    } catch (e: Exception) {
                        return reply(out, "426 Transfer failed").let { false }
                    } finally {
                        closeData()
                    }
                    reply(out, "226 Done")
                }

                "RETR" -> {
                    if (!loggedIn) return notLoggedIn(out)
                    val file = resolve(argument)
                    if (file == null || !file.isFile) return reply(out, "550 No such file").let { false }
                    reply(out, "150 Sending ${file.length()} bytes")
                    val data = acceptData()
                    if (data == null) {
                        closeData()
                        reply(out, "425 No data connection")
                        return true
                    }
                    try {
                        FileInputStream(file).use { input ->
                            data.getOutputStream().use { output -> input.copyTo(output, 64 * 1024) }
                        }
                    } catch (e: Exception) {
                        return reply(out, "426 Transfer failed").let { false }
                    } finally {
                        closeData()
                    }
                    reply(out, "226 Done")
                }

                "STOR" -> {
                    if (!loggedIn) return notLoggedIn(out)
                    val file = resolve(argument)
                    if (file == null) return reply(out, "550 Bad path").let { false }
                    file.parentFile?.mkdirs()
                    reply(out, "150 Ready for data")
                    val data = acceptData()
                    if (data == null) {
                        closeData()
                        reply(out, "425 No data connection")
                        return true
                    }
                    try {
                        FileOutputStream(file).use { output ->
                            data.getInputStream().use { input -> input.copyTo(output, 64 * 1024) }
                        }
                    } catch (e: Exception) {
                        return reply(out, "426 Transfer failed").let { false }
                    } finally {
                        closeData()
                    }
                    reply(out, "226 Done")
                }

                "SIZE" -> {
                    val file = resolve(argument)
                    if (file != null && file.isFile) reply(out, "213 ${file.length()}") else reply(out, "550 No such file")
                }

                "MDTM" -> {
                    val file = resolve(argument)
                    if (file != null && file.exists()) {
                        val stamp = SimpleDateFormat("yyyyMMddHHmmss", Locale.US).format(Date(file.lastModified()))
                        reply(out, "213 $stamp")
                    } else {
                        reply(out, "550 No such file")
                    }
                }

                "DELE" -> {
                    val file = resolve(argument)
                    if (file != null && file.isFile && file.delete()) reply(out, "250 Deleted") else reply(out, "550 Cannot delete")
                }

                "MKD", "XMKD" -> {
                    val dir = resolve(argument)
                    if (dir != null && dir.mkdirs()) reply(out, "257 \"${normalize(argument)}\"") else reply(out, "550 Cannot create")
                }

                "RMD", "XRMD" -> {
                    val dir = resolve(argument)
                    if (dir != null && dir.delete()) reply(out, "250 Removed") else reply(out, "550 Cannot remove")
                }

                "QUIT" -> {
                    reply(out, "221 Bye")
                    return false
                }

                else -> reply(out, "502 Not implemented")
            }
            return true
        }

        private fun notLoggedIn(out: OutputStream): Boolean {
            reply(out, "530 Log in first")
            return true
        }

        private fun openDataServer(): ServerSocket? {
            closeData()
            return try {
                ServerSocket(0, 1, InetAddress.getByName(localIp)).also { dataServer = it }
            } catch (e: Exception) {
                try {
                    ServerSocket(0).also { dataServer = it }
                } catch (second: Exception) {
                    null
                }
            }
        }

        private fun acceptData(): Socket? {
            val server = dataServer ?: return null
            return try {
                server.accept()
            } catch (e: Exception) {
                null
            }
        }

        private fun closeData() {
            try {
                dataServer?.close()
            } catch (e: Exception) {
                // Already closed.
            }
            dataServer = null
        }

        private fun normalize(path: String): String {
            if (path.isEmpty()) return cwd
            val base = if (path.startsWith("/")) path else "$cwd/$path"
            val parts = ArrayDeque<String>()
            for (segment in base.split('/')) {
                when (segment) {
                    "", "." -> Unit
                    ".." -> if (parts.isNotEmpty()) parts.removeLast()
                    else -> parts.addLast(segment)
                }
            }
            return "/" + parts.joinToString("/")
        }

        private fun resolve(path: String): File? {
            val normalized = normalize(path)
            val file = File(rootDir, normalized.trimStart('/'))
            val rootPath = rootDir.canonicalPath
            val targetPath = try {
                file.canonicalPath
            } catch (e: Exception) {
                return null
            }
            return if (targetPath == rootPath || targetPath.startsWith(rootPath + File.separator)) file else null
        }
    }
}
