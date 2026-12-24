<script setup lang="ts">
import type { ContentNavigationItem } from '@nuxt/content'
import { findPageHeadline } from '@nuxt/content/utils'
import { withoutTrailingSlash } from 'ufo'
import { stripDocChrome } from '~/utils/doc-page'
import { surroundForDocPath } from '~/utils/docs-nav'

definePageMeta({
  layout: 'docs'
})

const route = useRoute()
const { toc } = useAppConfig()
const navigation = inject<Ref<ContentNavigationItem[]>>('navigation')
const routePath = computed(() => withoutTrailingSlash(route.path))

const { data: page } = await useAsyncData(routePath.value, () =>
  queryCollection('docs').path(routePath.value).first()
)

if (!page.value) {
  throw createError({ statusCode: 404, statusMessage: 'Page not found', fatal: true })
}

stripDocChrome(page.value)

const surround = computed(() => surroundForDocPath(routePath.value))
const hasToc = computed(() => Boolean(page.value?.body?.toc?.links?.length))
const pageUi = computed(() => hasToc.value
  ? {
      root: 'flex flex-col lg:grid lg:grid-cols-[minmax(0,1fr)_13.5rem] lg:gap-8',
      center: 'lg:col-span-1 min-w-0',
      right: 'lg:col-span-1 order-first lg:order-last'
    }
  : {
      root: 'flex flex-col lg:grid lg:grid-cols-[minmax(0,1fr)]',
      center: 'lg:col-span-1 min-w-0'
    })

const title = page.value.seo?.title || page.value.title
const description = page.value.seo?.description || page.value.description

const socialTitle = `${title} · code-graph`

useSeoMeta({
  title,
  description,
  ogTitle: socialTitle,
  twitterTitle: socialTitle,
  ogDescription: description,
  twitterDescription: description
})

const headline = computed(() => findPageHeadline(navigation?.value, page.value?.path))

const links = computed(() => {
  const editStem = page.value?.stem || ''
  const out = []
  if (toc?.bottom?.edit && editStem) {
    out.push({
      icon: 'i-lucide-external-link',
      label: 'Edit this page',
      to: `${toc.bottom.edit}/${editStem}.md`,
      target: '_blank'
    })
  }
  return [...out, ...(toc?.bottom?.links || [])]
})
</script>

<template>
  <UPage
    v-if="page"
    :ui="pageUi"
  >
    <UPageHeader
      :title="page.title"
      :headline="headline"
    />

    <UPageBody>
      <ContentRenderer :value="page" />

      <USeparator v-if="surround?.some(Boolean)" />

      <UContentSurround :surround="surround" />
    </UPageBody>

    <template
      v-if="hasToc"
      #right
    >
      <UContentToc
        :title="toc?.title"
        :links="page.body.toc.links"
        :highlight="false"
        :ui="{
          link: 'items-start',
          linkText: 'whitespace-normal leading-snug'
        }"
      >
        <template
          v-if="toc?.bottom"
          #bottom
        >
          <div class="hidden lg:block space-y-6 mt-6">
            <USeparator type="dashed" />
            <UPageLinks
              :title="toc.bottom.title"
              :links="links"
            />
          </div>
        </template>
      </UContentToc>
    </template>
  </UPage>
</template>
