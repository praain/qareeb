package com.qareeb.app.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The server speaks paths, and a client can send anything. These pin the rule that a path either
 * becomes plain names or becomes nothing.
 */
class SafPathTest {

    @Test
    fun `a relative path is read from the working directory`() {
        assertEquals("/a/b", SafPath.normalize("b", "/a"))
        assertEquals("/a", SafPath.normalize("", "/a"))
    }

    @Test
    fun `an absolute path ignores the working directory`() {
        assertEquals("/x/y", SafPath.normalize("/x/y", "/a/b"))
    }

    @Test
    fun `going up stops at the root instead of climbing out`() {
        assertEquals("/", SafPath.normalize("../../..", "/"))
        // From /a/b, two levels up is the root: the second ".." has nothing left to climb.
        assertEquals("/", SafPath.normalize("../..", "/a/b"))
        assertEquals("/a", SafPath.normalize("..", "/a/b"))
        assertEquals("/a", SafPath.normalize("/a/../a", "/"))
    }

    @Test
    fun `repeated and trailing separators collapse`() {
        assertEquals("/a/b", SafPath.normalize("//a///b//", "/"))
    }

    @Test
    fun `segments of the root are empty`() {
        assertTrue(SafPath.segments("/").isEmpty())
        assertEquals(listOf("a", "b.txt"), SafPath.segments("/a/b.txt"))
        assertEquals(listOf("a"), SafPath.segments("a", "/"))
    }

    @Test
    fun `a plain name is a name`() {
        assertTrue(SafPath.isPlainName("photo.jpg"))
        assertTrue(SafPath.isPlainName("ملف مهم.txt"))
        assertTrue(SafPath.isPlainName("a b"))
    }

    @Test
    fun `names that could leave the folder are refused`() {
        assertFalse(SafPath.isPlainName(".."))
        assertFalse(SafPath.isPlainName("."))
        assertFalse(SafPath.isPlainName(""))
        assertFalse(SafPath.isPlainName("   "))
        assertFalse(SafPath.isPlainName("a/b"))
        assertFalse(SafPath.isPlainName("a\\b"))
        assertFalse(SafPath.isPlainName("a\u0000b"))
        assertFalse(SafPath.isPlainName("x".repeat(201)))
    }
}
