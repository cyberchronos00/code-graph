<template>
  <UContainer>
    <UPage :ui="{ root: 'flex flex-col lg:grid lg:grid-cols-[15rem_minmax(0,1fr)] lg:gap-8', left: 'lg:col-span-1', center: 'lg:col-span-1 min-w-0' }">
      <template #left>
        <UPageAside>
          <DocsSidebar />
        </UPageAside>
      </template>
      <slot />
    </UPage>
  </UContainer>
</template>
