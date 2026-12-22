<script setup lang="ts">
import { routerPush, goTo, openPath, logName } from './router'
import BoardLink from './components/BoardLink.vue'
import NameLink from './components/NameLink.vue'
import PathLink from './components/PathLink.vue'
import InfoCard from './components/InfoCard.vue'

const dyn = 'archive'

function open() {
  routerPush('inbox')
  goTo('settings')
  openPath('/archive')
  logName('inbox')
  routerPush(dyn)
}
</script>
<template>
  <BoardLink name="inbox">inbox</BoardLink>
  <BoardLink :name="'note'">note</BoardLink>
  <BoardLink :name="dyn">computed</BoardLink>
  <BoardLink name="missing-route">missing</BoardLink>
  <NameLink name="settings">settings</NameLink>
  <PathLink to="/archive">archive</PathLink>
  <PathLink :to="'/settings'">settings path</PathLink>
  <InfoCard name="inbox" />
  <router-link to="/">home</router-link>
</template>
