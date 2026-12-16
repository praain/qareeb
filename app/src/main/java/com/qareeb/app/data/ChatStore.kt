package com.qareeb.app.data

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/**
 * Keeps the conversation history on the phone.
 *
 * One file per device, one JSON object per line, appended as messages arrive. A line is small and
 * an append is cheap, so a burst of messages never rewrites the whole history. Progress and failure
 * are runtime state, not history, so they are not written.
 */
class ChatStore(context: Context) {

    private val dir: File = File(context.filesDir, "chats").apply { mkdirs() }

    fun loadAll(): Map<String, List<ChatItem>> {
        val result = LinkedHashMap<String, List<ChatItem>>()
        val files = dir.listFiles() ?: return result
        for (file in files) {
            if (!file.isFile) continue
            val items = readFile(file)
            if (items.isNotEmpty()) result[file.nameWithoutExtension] = items
        }
        return result
    }

    fun append(peerId: String, item: ChatItem) {
        try {
            fileFor(peerId).appendText(item.toJson().toString() + "\n")
        } catch (e: Exception) {
            // A full disk must not take the conversation down.
        }
    }

    fun save(peerId: String, items: List<ChatItem>) {
        try {
            val text = items.joinToString(separator = "\n") { it.toJson().toString() }
            fileFor(peerId).writeText(text)
        } catch (e: Exception) {
            // Same.
        }
    }

    fun clear() {
        try {
            dir.listFiles()?.forEach { it.delete() }
        } catch (e: Exception) {
            // Nothing to clear.
        }
    }

    private fun fileFor(peerId: String): File {
        val safe = peerId.replace(Regex("[^A-Za-z0-9_-]"), "_")
        return File(dir, "$safe.jsonl")
    }

    private fun readFile(file: File): List<ChatItem> {
        val items = ArrayList<ChatItem>()
        try {
            file.forEachLine { line ->
                if (line.isNotBlank()) {
                    parse(line)?.let { items.add(it) }
                }
            }
        } catch (e: Exception) {
            return items
        }
        return items
    }

    private fun parse(line: String): ChatItem? = try {
        val json = JSONObject(line)
        ChatItem(
            id = json.optString("id"),
            mine = json.optBoolean("mine"),
            ts = json.optLong("ts"),
            text = if (json.has("text")) json.optString("text") else null,
            fileName = if (json.has("fileName")) json.optString("fileName") else null,
            filePath = if (json.has("filePath")) json.optString("filePath") else null,
            mime = if (json.has("mime")) json.optString("mime") else null,
            size = json.optLong("size")
        )
    } catch (e: Exception) {
        null
    }

    private fun ChatItem.toJson(): JSONObject {
        val json = JSONObject()
        json.put("id", id)
        json.put("mine", mine)
        json.put("ts", ts)
        if (text != null) json.put("text", text)
        if (fileName != null) json.put("fileName", fileName)
        if (filePath != null) json.put("filePath", filePath)
        if (mime != null) json.put("mime", mime)
        if (size > 0L) json.put("size", size)
        return json
    }
}
