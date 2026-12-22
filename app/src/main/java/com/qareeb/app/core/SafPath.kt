package com.qareeb.app.core

/**
 * Paths as the file server speaks them.
 *
 * Everything here is pure: a path arrives as text from a client that may be careless or hostile,
 * and it becomes a list of plain names or nothing at all. The rule is simple and absolute: a name
 * that could climb out of the shared folder is not a name, it is a refusal.
 */
object SafPath {

    private const val MAX_NAME = 200

    /** A path normalised against the working directory, always starting at the root. */
    fun normalize(path: String, cwd: String = "/"): String {
        val base = when {
            path.isEmpty() -> cwd
            path.startsWith("/") -> path
            else -> "$cwd/$path"
        }
        val parts = ArrayDeque<String>()
        for (segment in base.split('/')) {
            when (segment) {
                "", "." -> Unit
                // Going up stops at the root instead of climbing out of it.
                ".." -> if (parts.isNotEmpty()) parts.removeLast()
                else -> parts.addLast(segment)
            }
        }
        return "/" + parts.joinToString("/")
    }

    /** The segments of a normalised path; the root is the empty list. */
    fun segments(path: String, cwd: String = "/"): List<String> {
        val normal = normalize(path, cwd)
        if (normal == "/") return emptyList()
        return normal.trimStart('/').split('/').filter { it.isNotEmpty() }
    }

    /**
     * Whether a single segment is a name a file may have.
     *
     * It is the last line of defence before a name reaches the storage: no separators, no parent
     * reference, no NUL, nothing that some filesystem somewhere treats as a path.
     */
    fun isPlainName(name: String): Boolean {
        if (name.isEmpty() || name.length > MAX_NAME) return false
        if (name == "." || name == "..") return false
        if (name.any { it == '/' || it == '\\' || it == '\u0000' }) return false
        return name.isNotBlank()
    }
}
