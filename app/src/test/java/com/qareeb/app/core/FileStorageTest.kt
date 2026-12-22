package com.qareeb.app.core

import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.io.File
import java.nio.file.Files

/**
 * The storage contract, exercised on a real folder. The same tests would apply to a picked folder
 * on a phone, which is why the interface exists: the server above it does not know the difference.
 */
class FileStorageTest {

    private lateinit var root: File
    private lateinit var storage: FileStorage

    @Before
    fun setUp() {
        root = Files.createTempDirectory("qareeb-store").toFile()
        storage = FileStorage(root)
    }

    @After
    fun tearDown() {
        root.deleteRecursively()
    }

    @Test
    fun `writing then reading gives back the same bytes`() {
        val text = "hello من التليفون"
        storage.openWrite(listOf("a.txt"), append = false)!!.use { it.write(text.toByteArray()) }
        val read = storage.openRead(listOf("a.txt"))!!.use { it.readBytes().toString(Charsets.UTF_8) }
        assertEquals(text, read)
    }

    @Test
    fun `a file in a folder that does not exist yet is created with its folders`() {
        storage.openWrite(listOf("photos", "day", "a.txt"), append = false)!!.use { it.write(byteArrayOf(1)) }
        val entry = storage.stat(listOf("photos", "day", "a.txt"))
        assertNotNull(entry)
        assertEquals(1L, entry!!.size)
        assertFalse(entry.directory)
    }

    @Test
    fun `appending adds to the end instead of replacing`() {
        storage.openWrite(listOf("log.txt"), append = false)!!.use { it.write("one".toByteArray()) }
        storage.openWrite(listOf("log.txt"), append = true)!!.use { it.write("two".toByteArray()) }
        val read = storage.openRead(listOf("log.txt"))!!.use { it.readBytes().toString(Charsets.UTF_8) }
        assertEquals("onetwo", read)
    }

    @Test
    fun `listing shows what is there, folders first by name`() {
        storage.openWrite(listOf("b.txt"), append = false)!!.close()
        storage.mkdir(listOf("A-folder"))
        val names = storage.list(emptyList())!!.map { it.name }
        assertEquals(listOf("A-folder", "b.txt"), names)
    }

    @Test
    fun `a path that would leave the folder is refused`() {
        assertNull(storage.stat(listOf("..")))
        assertNull(storage.openRead(listOf("..", "etc", "passwd")))
        assertNull(storage.openWrite(listOf("..", "escape.txt"), append = false))
        assertFalse(File(root.parentFile, "escape.txt").exists())
    }

    @Test
    fun `deleting removes a file and refuses the root`() {
        storage.openWrite(listOf("gone.txt"), append = false)!!.close()
        assertTrue(storage.delete(listOf("gone.txt")))
        assertNull(storage.stat(listOf("gone.txt")))
        assertFalse(storage.delete(emptyList()))
        assertTrue(root.exists())
    }

    @Test
    fun `reading a folder is not reading a file`() {
        storage.mkdir(listOf("folder"))
        assertNull(storage.openRead(listOf("folder")))
        assertNull(storage.openRead(listOf("never-there")))
    }
}
