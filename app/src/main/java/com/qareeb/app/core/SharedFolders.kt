package com.qareeb.app.core

import android.content.Context
import android.content.Intent
import android.net.Uri
import org.json.JSONArray
import org.json.JSONObject

/** One folder the owner picked in the system picker. */
data class SharedFolder(val name: String, val uri: String)

/**
 * The folders the owner has chosen to share, remembered across restarts.
 *
 * The app never walks the phone's storage on its own: a folder is here only because the owner
 * picked it in the system picker, and the permission is a persisted one tied to that exact folder.
 * Removing it here gives the permission back, so a folder that is no longer shared is not still
 * readable by the app.
 */
class SharedFolders(private val context: Context) {

    private val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    fun load(): List<SharedFolder> {
        val raw = prefs.getString(KEY, null) ?: return emptyList()
        return runCatching {
            val array = JSONArray(raw)
            (0 until array.length()).mapNotNull { index ->
                val item = array.optJSONObject(index) ?: return@mapNotNull null
                val name = item.optString("name")
                val uri = item.optString("uri")
                if (name.isEmpty() || uri.isEmpty()) null else SharedFolder(name, uri)
            }
        }.getOrDefault(emptyList())
    }

    /**
     * Adds a folder the owner just picked. Returns null when the folder cannot be kept: a picker
     * result that grants no persisted access is useless after this process ends.
     */
    fun add(treeUri: Uri): SharedFolder? {
        val existing = load()
        if (existing.any { it.uri == treeUri.toString() }) return null
        if (!persist(treeUri)) return null
        val name = uniqueName(label(treeUri), existing.map { it.name })
        val folder = SharedFolder(name, treeUri.toString())
        save(existing + folder)
        return folder
    }

    fun remove(name: String) {
        val existing = load()
        val gone = existing.firstOrNull { it.name == name } ?: return
        save(existing - gone)
        runCatching {
            context.contentResolver.releasePersistableUriPermission(
                Uri.parse(gone.uri),
                Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION
            )
        }
    }

    /** Whether the system still honours the grant for a folder; a revoked one is not usable. */
    fun isUsable(folder: SharedFolder): Boolean = runCatching {
        val uri = Uri.parse(folder.uri)
        context.contentResolver.persistedUriPermissions.any {
            it.uri == uri && it.isReadPermission
        }
    }.getOrDefault(false)

    private fun persist(treeUri: Uri): Boolean {
        val full = Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION
        val readOnly = Intent.FLAG_GRANT_READ_URI_PERMISSION
        // Some providers grant read only; a folder that can be read is still worth sharing.
        return runCatching {
            context.contentResolver.takePersistableUriPermission(treeUri, full)
            true
        }.getOrElse {
            runCatching {
                context.contentResolver.takePersistableUriPermission(treeUri, readOnly)
                true
            }.getOrDefault(false)
        }
    }

    /** A readable name for the folder, from the document id the provider reports. */
    private fun label(treeUri: Uri): String {
        val id = runCatching { android.provider.DocumentsContract.getTreeDocumentId(treeUri) }
            .getOrNull()
            ?: return "Folder"
        val tail = id.substringAfterLast('/').substringAfterLast(':')
        val clean = tail.trim()
        return if (clean.isEmpty()) "Folder" else clean
    }

    private fun uniqueName(base: String, taken: List<String>): String {
        if (base !in taken) return base
        var index = 2
        while ("$base ($index)" in taken) index += 1
        return "$base ($index)"
    }

    private fun save(folders: List<SharedFolder>) {
        val array = JSONArray()
        folders.forEach { folder ->
            array.put(JSONObject().put("name", folder.name).put("uri", folder.uri))
        }
        prefs.edit().putString(KEY, array.toString()).apply()
    }

    private companion object {
        const val PREFS = "qareeb_shared_folders"
        const val KEY = "folders"
    }
}
