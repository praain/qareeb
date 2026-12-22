package com.qareeb.app.core

import java.io.InputStream
import java.io.OutputStream

/**
 * Several folders served as one tree.
 *
 * A client connects to one place and sees the folders the owner shared as the top level, which is
 * how a person expects a phone to look when they open it from a computer. Each top-level name
 * belongs to exactly one storage, and the rest of the path is passed to it untouched.
 */
class SharedStorage(private val roots: List<Pair<String, Storage>>) : Storage {

    /** The names at the top level, in the order the owner shared them. */
    fun rootNames(): List<String> = roots.map { it.first }

    override fun list(inside: List<String>): List<Storage.Entry>? {
        if (inside.isEmpty()) {
            return roots.map { (name, storage) ->
                Storage.Entry(
                    name = name,
                    directory = true,
                    size = 0L,
                    modified = storage.stat(emptyList())?.modified ?: 0L
                )
            }
        }
        val (storage, rest) = split(inside) ?: return null
        return storage.list(rest)
    }

    override fun stat(inside: List<String>): Storage.Entry? {
        if (inside.isEmpty()) return Storage.Entry("", true, 0L, 0L)
        val (storage, rest) = split(inside) ?: return null
        val entry = storage.stat(rest) ?: return null
        // The top level is named after the shared folder, not after the provider's document.
        return if (rest.isEmpty()) entry.copy(name = inside.first(), directory = true) else entry
    }

    override fun openRead(inside: List<String>): InputStream? {
        if (inside.isEmpty()) return null
        val (storage, rest) = split(inside) ?: return null
        return storage.openRead(rest)
    }

    override fun openWrite(inside: List<String>, append: Boolean): OutputStream? {
        if (inside.size < 2) return null
        val (storage, rest) = split(inside) ?: return null
        return storage.openWrite(rest, append)
    }

    override fun delete(inside: List<String>): Boolean {
        if (inside.size < 2) return false
        val (storage, rest) = split(inside) ?: return false
        return storage.delete(rest)
    }

    override fun mkdir(inside: List<String>): Boolean {
        if (inside.size < 2) return false
        val (storage, rest) = split(inside) ?: return false
        return storage.mkdir(rest)
    }

    private fun split(inside: List<String>): Pair<Storage, List<String>>? {
        if (inside.isEmpty()) return null
        val root = roots.firstOrNull { it.first == inside.first() } ?: return null
        return root.second to inside.drop(1)
    }
}
