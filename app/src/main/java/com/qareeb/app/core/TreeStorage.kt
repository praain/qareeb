package com.qareeb.app.core

import android.content.Context
import android.net.Uri
import androidx.documentfile.provider.DocumentFile
import java.io.InputStream
import java.io.OutputStream

/**
 * One folder the owner picked, reached through the system's document provider.
 *
 * Nothing here touches a filesystem path: a document is addressed by the provider's own URI, so the
 * app sees exactly the folder that was granted and nothing beside it. That is also why it works on
 * a folder on a memory card or on a provider that is not a filesystem at all.
 */
class TreeStorage(private val context: Context, private val treeUri: Uri) : Storage {

    private fun root(): DocumentFile? =
        runCatching { DocumentFile.fromTreeUri(context, treeUri) }.getOrNull()

    private fun document(inside: List<String>): DocumentFile? {
        if (inside.any { !SafPath.isPlainName(it) }) return null
        var current = root() ?: return null
        for (name in inside) {
            if (!current.isDirectory) return null
            current = current.findFile(name) ?: return null
        }
        return current
    }

    private fun parentOf(inside: List<String>): DocumentFile? {
        if (inside.isEmpty()) return null
        val parent = document(inside.dropLast(1)) ?: return null
        return if (parent.isDirectory) parent else null
    }

    override fun list(inside: List<String>): List<Storage.Entry>? {
        val dir = document(inside) ?: return null
        if (!dir.isDirectory) return null
        return dir.listFiles().map { toEntry(it) }.sortedBy { it.name.lowercase() }
    }

    override fun stat(inside: List<String>): Storage.Entry? = document(inside)?.let { toEntry(it) }

    override fun openRead(inside: List<String>): InputStream? {
        val file = document(inside) ?: return null
        if (file.isDirectory) return null
        return runCatching { context.contentResolver.openInputStream(file.uri) }.getOrNull()
    }

    override fun openWrite(inside: List<String>, append: Boolean): OutputStream? {
        if (inside.isEmpty()) return null
        val name = inside.last()
        if (!SafPath.isPlainName(name)) return null
        val parent = parentOf(inside) ?: return null
        val existing = parent.findFile(name)
        val target = when {
            existing != null && existing.isFile -> existing
            existing != null -> return null
            else -> parent.createFile(mimeFor(name), name) ?: return null
        }
        val mode = if (append) "wa" else "wt"
        return runCatching { context.contentResolver.openOutputStream(target.uri, mode) }.getOrNull()
            ?: runCatching { context.contentResolver.openOutputStream(target.uri, "w") }.getOrNull()
    }

    override fun delete(inside: List<String>): Boolean {
        if (inside.isEmpty()) return false
        val target = document(inside) ?: return false
        return runCatching { target.delete() }.getOrDefault(false)
    }

    override fun mkdir(inside: List<String>): Boolean {
        if (inside.isEmpty()) return false
        val name = inside.last()
        if (!SafPath.isPlainName(name)) return false
        val parent = parentOf(inside) ?: return false
        if (parent.findFile(name) != null) return false
        return runCatching { parent.createDirectory(name) != null }.getOrDefault(false)
    }

    private fun toEntry(file: DocumentFile): Storage.Entry = Storage.Entry(
        name = file.name ?: "?",
        directory = file.isDirectory,
        size = if (file.isDirectory) 0L else file.length(),
        modified = file.lastModified()
    )

    private fun mimeFor(name: String): String {
        val extension = name.substringAfterLast('.', "").lowercase()
        return when (extension) {
            "jpg", "jpeg" -> "image/jpeg"
            "png" -> "image/png"
            "gif" -> "image/gif"
            "webp" -> "image/webp"
            "mp4" -> "video/mp4"
            "mkv" -> "video/x-matroska"
            "mp3" -> "audio/mpeg"
            "m4a" -> "audio/mp4"
            "pdf" -> "application/pdf"
            "txt" -> "text/plain"
            "json" -> "application/json"
            "zip" -> "application/zip"
            "apk" -> "application/vnd.android.package-archive"
            else -> "application/octet-stream"
        }
    }
}
