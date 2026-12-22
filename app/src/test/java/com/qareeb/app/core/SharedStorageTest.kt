package com.qareeb.app.core

import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.io.File
import java.nio.file.Files

/** Several shared folders look like one tree, and nothing above the top level is reachable. */
class SharedStorageTest {

    private lateinit var first: File
    private lateinit var second: File
    private lateinit var storage: SharedStorage

    @Before
    fun setUp() {
        first = Files.createTempDirectory("qareeb-a").toFile()
        second = Files.createTempDirectory("qareeb-b").toFile()
        storage = SharedStorage(
            listOf(
                "qareeb" to FileStorage(first),
                "Camera" to FileStorage(second)
            )
        )
    }

    @After
    fun tearDown() {
        first.deleteRecursively()
        second.deleteRecursively()
    }

    @Test
    fun `the top level is the shared folders themselves`() {
        val entries = storage.list(emptyList())!!
        assertEquals(listOf("qareeb", "Camera"), entries.map { it.name })
        assertTrue(entries.all { it.directory })
    }

    @Test
    fun `a file inside a shared folder is reached through its name`() {
        storage.openWrite(listOf("Camera", "a.jpg"), append = false)!!.use { it.write(byteArrayOf(1, 2, 3)) }
        val entry = storage.stat(listOf("Camera", "a.jpg"))
        assertEquals(3L, entry!!.size)
        assertEquals(listOf("a.jpg"), storage.list(listOf("Camera"))!!.map { it.name })
    }

    @Test
    fun `each folder stays in its own place`() {
        storage.openWrite(listOf("Camera", "a.jpg"), append = false)!!.close()
        assertNull(storage.stat(listOf("qareeb", "a.jpg")))
        assertTrue(File(second, "a.jpg").exists())
        assertFalse(File(first, "a.jpg").exists())
    }

    @Test
    fun `a name that is not a shared folder is nothing`() {
        assertNull(storage.list(listOf("Elsewhere")))
        assertNull(storage.stat(listOf("Elsewhere", "a.jpg")))
        assertNull(storage.openRead(listOf("Elsewhere", "a.jpg")))
    }

    @Test
    fun `the top level itself cannot be written, deleted or removed`() {
        assertNull(storage.openWrite(listOf("qareeb"), append = false))
        assertFalse(storage.delete(emptyList()))
        assertFalse(storage.delete(listOf("qareeb")))
        assertFalse(storage.mkdir(emptyList()))
    }

    @Test
    fun `a folder can be made inside a shared folder`() {
        assertTrue(storage.mkdir(listOf("qareeb", "new")))
        assertTrue(File(first, "new").isDirectory)
    }
}
