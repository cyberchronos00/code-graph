<script setup>
import { io } from 'socket.io-client'
const socket = io('http://localhost:3000')
socket.on('chat:message', (m) => { console.log(m) })
function send() { socket.emit('chat:send', 'hi') }
</script>
<template><button @click="send">x</button></template>
