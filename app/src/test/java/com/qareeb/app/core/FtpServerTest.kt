package com.qareeb.app.core

import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.io.BufferedReader
import java.io.File
import java.io.InputStreamReader
import java.net.Socket
import java.nio.file.Files

/**
 * The FTP server, spoken to the way a real client speaks to it.
 *
 * The server was rewritten to serve whatever storage it is given instead of one folder, so this is
 * the check that the protocol still behaves: log in, list, download, upload, and refuse a delete
 * that the owner did not allow.
 */
class FtpServerTest {

    private lateinit var root: File
    private lateinit var server: FtpServer
    private var port = 0

    @Before
    fun setUp() {
        root = Files.createTempDirectory("qareeb-ftp").toFile()
        File(root, "hello.txt").writeText("from the phone")
        port = freePort()
        server = FtpServer(
            storage = FileStorage(root),
            user = "qareeb",
            pass = "1234",
            localIp = "127.0.0.1",
            port = port,
            requirePin = true,
            allowDelete = false
        )
        assertTrue(server.start())
    }

    @After
    fun tearDown() {
        server.stop()
        root.deleteRecursively()
    }

    private fun freePort(): Int = java.net.ServerSocket(0).use { it.localPort }

    private class Client(port: Int) : AutoCloseable {
        val socket = Socket("127.0.0.1", port).apply { soTimeout = 5000 }
        private val reader = BufferedReader(InputStreamReader(socket.getInputStream()))

        fun line(): String = reader.readLine() ?: ""

        fun send(command: String): String {
            socket.getOutputStream().write((command + "\r\n").toByteArray())
            socket.getOutputStream().flush()
            return line()
        }

        /** PASV, then the data connection it announced. */
        fun passive(): Socket {
            val reply = send("PASV")
            val numbers = Regex("(\\d+),(\\d+),(\\d+),(\\d+),(\\d+),(\\d+)").find(reply)!!
                .groupValues.drop(1).map { it.toInt() }
            val host = "${numbers[0]}.${numbers[1]}.${numbers[2]}.${numbers[3]}"
            val dataPort = numbers[4] * 256 + numbers[5]
            return Socket(host, dataPort).apply { soTimeout = 5000 }
        }

        override fun close() = socket.close()
    }

    private fun login(): Client {
        val client = Client(port)
        assertEquals("220", client.line().take(3))
        assertEquals("331", client.send("USER qareeb").take(3))
        assertEquals("230", client.send("PASS 1234").take(3))
        return client
    }

    @Test
    fun `a wrong password is refused`() {
        val client = Client(port)
        client.line()
        assertEquals("331", client.send("USER qareeb").take(3))
        assertTrue(client.send("PASS 9999").startsWith("530"))
        client.close()
    }

    @Test
    fun `listing shows the folder contents`() {
        login().use { client ->
            val data = client.passive()
            assertEquals("150", client.send("LIST").take(3))
            val text = data.getInputStream().readBytes().toString(Charsets.UTF_8)
            data.close()
            assertTrue(text.contains("hello.txt"))
            assertEquals("226", client.line().take(3))
        }
    }

    @Test
    fun `a download gives back the same bytes`() {
        login().use { client ->
            assertEquals("213 14", client.send("SIZE hello.txt").trim())
            val data = client.passive()
            assertEquals("150", client.send("RETR hello.txt").take(3))
            val text = data.getInputStream().readBytes().toString(Charsets.UTF_8)
            data.close()
            assertEquals("from the phone", text)
            assertEquals("226", client.line().take(3))
        }
    }

    @Test
    fun `an upload lands on the disk`() {
        login().use { client ->
            val data = client.passive()
            assertEquals("150", client.send("STOR added.txt").take(3))
            data.getOutputStream().use { it.write("sent from the laptop".toByteArray()) }
            assertEquals("226", client.line().take(3))
            assertEquals("sent from the laptop", File(root, "added.txt").readText())
        }
    }

    @Test
    fun `deleting is refused while it is off, and works when it is on`() {
        login().use { client ->
            assertTrue(client.send("DELE hello.txt").startsWith("550"))
            assertTrue(File(root, "hello.txt").exists())
        }

        server.stop()
        port = freePort()
        server = FtpServer(
            storage = FileStorage(root),
            user = "qareeb",
            pass = "1234",
            localIp = "127.0.0.1",
            port = port,
            allowDelete = true
        )
        assertTrue(server.start())
        login().use { client ->
            assertEquals("250", client.send("DELE hello.txt").take(3))
            assertTrue(!File(root, "hello.txt").exists())
        }
    }

    @Test
    fun `a path that climbs out of the folder finds nothing`() {
        login().use { client ->
            val reply = client.send("SIZE ../qareeb-ftp-nothing.txt")
            assertTrue(reply.startsWith("550"))
        }
    }

    @Test
    fun `the listing of a folder that is not there is a refusal, not an empty list`() {
        login().use { client ->
            assertTrue(client.send("CWD nowhere").startsWith("550"))
        }
    }
}
