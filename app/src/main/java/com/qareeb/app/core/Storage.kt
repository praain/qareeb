package com.qareeb.app.core

import java.io.File
import java.io.FileInputStream
import java.io.FileOutputStream
import java.io.InputStream
import java.io.OutputStream

/**
 * Where a shared file actually lives.
 *
 * The app used to serve one folder inside its own storage, which needed no permissions but also
 * meant the phone could only ever offer what was sent to it. Android's scoped storage changed the
 * rule: an app reads the folders the owner picks in the system picker, and nothing else. This
 * interface is the seam: the FTP server speaks paths, and whatever is behind them answers.
 *
 * A path is a list of segments, never a string: the root is the empty list, `["Photos"]` is the
 * folder named Photos at the top, `["Photos", "a.jpg"]` is a file inside it.
 */
interface Storage {

    data class Entry(
        val name: String,
        val directory: Boolean,
        val size: Long,
        val modified: Long
    )

    /** The children of a folder, or null when there is no such folder. */
    fun list(inside: List<String>): List<Entry>?

    /** One entry, or null when it is not there. */
    fun stat(inside: List<String>): Entry?

    fun openRead(inside: List<String>): InputStream?

    /** Writes a file, creating the folders above it. [append] continues an existing file. */
    fun openWrite(inside: List<String>, append: Boolean): OutputStream?

    fun delete(inside: List<String>): Boolean

    fun mkdir(inside: List<String>): Boolean
}

/**
 * A folder in the app's own storage, on the filesystem.
 *
 * It is still the right home for the folder the app receives files into: that folder belongs to
 * the app, needs no permission, and works on every Android version.
 */
class FileStorage(private val root: File) : Storage {

    override fun list(inside: List<String>): List<Storage.Entry>? {
        val dir = fileFor(inside) ?: return null
        if (!dir.isDirectory) return null
        return dir.listFiles()?.map { toEntry(it) }?.sortedBy { it.name.lowercase() }
    }

    override fun stat(inside: List<String>): Storage.Entry? {
        val file = fileFor(inside) ?: return null
        return if (file.exists()) toEntry(file) else null
    }

    override fun openRead(inside: List<String>): InputStream? {
        val file = fileFor(inside) ?: return null
        if (!file.isFile) return null
        return runCatching { FileInputStream(file) }.getOrNull()
    }

    override fun openWrite(inside: List<String>, append: Boolean): OutputStream? {
        val file = fileFor(inside) ?: return null
        if (inside.isEmpty()) return null
        file.parentFile?.mkdirs()
        return runCatching { FileOutputStream(file, append) }.getOrNull()
    }

    override fun delete(inside: List<String>): Boolean {
        if (inside.isEmpty()) return false
        val file = fileFor(inside) ?: return false
        return runCatching { file.delete() }.getOrDefault(false)
    }

    override fun mkdir(inside: List<String>): Boolean {
        if (inside.isEmpty()) return false
        val file = fileFor(inside) ?: return false
        return runCatching { file.mkdirs() }.getOrDefault(false)
    }

    private fun toEntry(file: File): Storage.Entry = Storage.Entry(
        name = file.name,
        directory = file.isDirectory,
        size = if (file.isDirectory) 0L else file.length(),
        modified = file.lastModified()
    )

    /** The file behind a path, or null when the path would leave the folder. */
    private fun fileFor(inside: List<String>): File? {
        if (inside.any { !SafPath.isPlainName(it) }) return null
        val target = if (inside.isEmpty()) root else File(root, inside.joinToString(File.separator))
        val rootPath = runCatching { root.canonicalPath }.getOrNull() ?: return null
        val targetPath = runCatching { target.canonicalPath }.getOrNull() ?: return null
        return if (targetPath == rootPath || targetPath.startsWith(rootPath + File.separator)) target else null
    }
}
