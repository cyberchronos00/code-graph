REDIS = {
    "HOST": "redis.cache.example",
    "PORT": 6380,
    "DATABASE": 1,
}

CACHES = {
    "default": {
        "BACKEND": "django_redis.cache.RedisCache",
        "LOCATION": f"redis://{REDIS['HOST']}:{REDIS['PORT']}/{REDIS['DATABASE']}",
    }
}
