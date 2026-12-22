package app

class Thumbnails {
    private val cache = HashMap<String, String>()
    private var density = 2

    fun thumbnail(url: String, size: Int): String {
        val rendered = render(url, size)
        cache.put(url, rendered)
        return rendered
    }

    fun badge(url: String, size: Int): String {
        val rendered = render(url, size)
        cache["$url-$size"] = rendered
        return rendered
    }

    fun icon(url: String, size: Int): String {
        val rendered = render(url, size * density)
        cache["$url-$size"] = rendered
        return rendered
    }

    fun put(url: String, image: String) {
        cache[url] = image
    }

    private fun render(url: String, size: Int): String = url + size
}

annotation class Composable
fun remember(block: () -> Any) = Any()
fun mutableIntStateOf(n: Int) = n

class ComposeThumbs {
    private val cache = HashMap<String, String>()

    @Composable
    fun Screen() {
        var size by remember { mutableIntStateOf(16) }
        fun thumbnail(url: String): String {
            val rendered = render(url, size)
            cache.put(url, rendered)
            return rendered
        }
        fun badge(url: String): String {
            val rendered = render(url, size)
            cache["$url-$size"] = rendered
            return rendered
        }
    }

    private fun render(url: String, size: Int): String = url + size
}
