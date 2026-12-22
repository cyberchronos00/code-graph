package com.example.client

import android.content.ContentResolver
import android.content.ContentUris
import android.content.ContentValues
import android.net.Uri

class NotesClient(private val resolver: ContentResolver) {
    fun load() {
        val uri = Uri.parse("content://com.example.app.notes/items")
        resolver.query(uri, null, null, null, null)
        resolver.insert(Uri.withAppendedPath(uri, "new"), ContentValues())
        val one = ContentUris.withAppendedId(Uri.parse("content://com.example.app.notes.alt/items"), 7)
        resolver.update(one, ContentValues(), null, null)
        resolver.delete(Uri.parse("content://com.example.app.notes/items/7"), null, null)
        resolver.call(uri, "ping", null, null)
    }

    fun unknownAuthority() {
        resolver.query(Uri.parse("content://org.other.missing/x"), null, null, null, null)
    }

    fun notAProvider() {
        resolver.query(Uri.parse("https://example.com/items"), null, null, null, null)
    }
}
