<script setup lang="ts">
import { useAuthStore } from '~/stores/auth'

/**
 * Dashboard welcome banner: dark-green gradient, time-based greeting on the
 * Asia/Phnom_Penh business timezone and a static welcome line.
 *
 * Hydration-safe: the greeting depends on the client clock, so it renders
 * only after mount (SSR shows an empty placeholder); a 30 s timer keeps it
 * correct when the app stays open across a morning/afternoon/evening boundary.
 */
const { t } = useI18n()
const authStore = useAuthStore()

const BUSINESS_TIMEZONE = 'Asia/Phnom_Penh'

const ready = ref(false)
const hour = ref(0)

function refresh() {
  try {
    const parts = new Intl.DateTimeFormat('en-US', {
      timeZone: BUSINESS_TIMEZONE,
      hourCycle: 'h23',
      hour: 'numeric',
    }).formatToParts(new Date())
    hour.value = Number(parts.find(part => part.type === 'hour')?.value ?? 0)
  }
  catch {
    hour.value = new Date().getHours()
  }
}

let timer: ReturnType<typeof setInterval> | undefined
onMounted(() => {
  refresh()
  ready.value = true
  timer = setInterval(refresh, 30_000)
})
onBeforeUnmount(() => clearInterval(timer))

/** 05:00–11:59 morning, 12:00–17:59 afternoon, otherwise evening. */
const greetingKey = computed(() => {
  if (hour.value >= 5 && hour.value < 12) return 'app.dashboard.greetingMorning'
  if (hour.value >= 12 && hour.value < 18) return 'app.dashboard.greetingAfternoon'
  return 'app.dashboard.greetingEvening'
})

const greetingIcon = computed(() => {
  if (greetingKey.value === 'app.dashboard.greetingMorning') return 'i-lucide-sunrise'
  if (greetingKey.value === 'app.dashboard.greetingAfternoon') return 'i-lucide-sun'
  return 'i-lucide-moon'
})

/** First name only, from the signed-in profile (never hardcoded). */
const firstName = computed(() => {
  const name = String(authStore.user?.name ?? '').trim()
  return name ? name.split(/\s+/)[0] : ''
})

const greeting = computed(() => {
  const base = t(greetingKey.value)
  return firstName.value ? `${base}, ${firstName.value}` : base
})
</script>

<template>
  <section
    class="relative overflow-hidden rounded-lg bg-gradient-to-r from-emerald-950 via-emerald-800 to-emerald-600 p-4 text-white ring-1 ring-black/10 sm:p-6"
    :aria-label="t('app.dashboard.welcomeMessage')"
  >
    <!-- Decorative watermark icon: right-aligned on wide screens, hidden on mobile. -->
    <UIcon
      :name="greetingIcon"
      class="pointer-events-none absolute -right-3 -top-3 hidden size-28 text-white/15 sm:block sm:size-36"
      aria-hidden="true"
    />
    <div class="relative max-w-full">
      <p class="text-lg font-semibold sm:text-2xl">
        <!-- Client clock → render after hydration to avoid a mismatch. -->
        <ClientOnly>{{ greeting }}!<template #fallback>&nbsp;</template></ClientOnly>
      </p>
      <p class="mt-1 text-xs text-white/80 sm:text-sm">{{ t('app.dashboard.welcomeMessage') }}</p>
    </div>
  </section>
</template>
