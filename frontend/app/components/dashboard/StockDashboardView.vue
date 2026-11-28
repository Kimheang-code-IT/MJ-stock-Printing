<script setup lang="ts">
import type { DateValue } from '@internationalized/date'
import type { EChartsCoreOption } from 'echarts/core'
import { useAppHeader } from '~/composables/layout/useAppHeader'
import { usePageSeo } from '~/composables/usePageSeo'
import { formatMoney } from '~/composables/module/useModule'
import { formatCompact, formatDate } from '~/utils/format/format-service'
import { useFinanceRepository } from '~/repositories/index'
import type { DashboardSummary } from '~/repositories/contracts/entities'
import { datePickerPopoverContent, parsePickerValue, serializePickerValue } from '~/utils/date-picker'
import { apiErrorMessage } from '~/utils/api/errors'

/** Lazy chart: keeps the ~670 KB ECharts/vue-echarts chunk out of the
 *  landing route's initial JS — it loads only when the chart first renders. */
const LazyDashboardChart = defineAsyncComponent(
  () => import('~/components/dashboard/AppEChart.vue'),
)

/**
 * Stock & POS dashboard: exactly four KPI cards in one desktop row
 * (lg:grid-cols-4), an income/expense chart (date-filtered, auto-fit
 * height) and the complete Business Summary snapshot panel.
 */
const preferences = usePreferencesStore()
const financeRepository = useFinanceRepository()
const { t } = useI18n()
const { setTitle, setBreadcrumbs, clear } = useAppHeader()

onBeforeUnmount(clear)
usePageSeo({ title: () => t('app.pages.dashboard') })
watch(() => t('app.pages.dashboard'), (title) => {
  setTitle(title)
  setBreadcrumbs([{ label: title }])
}, { immediate: true })

const money = (value: unknown) => formatMoney(value, preferences.currency)

const serverSummary = ref<DashboardSummary | null>(null)
const chartSummary = ref<DashboardSummary | null>(null)
const summaryLoading = ref(false)
const chartLoading = ref(false)
const summaryError = ref<string | null>(null)

const now = new Date()
const pad2 = (n: number) => String(n).padStart(2, '0')
function monthBounds(date = new Date()) {
  const y = date.getFullYear()
  const m = date.getMonth()
  const last = new Date(y, m + 1, 0).getDate()
  return {
    start: `${y}-${pad2(m + 1)}-01`,
    end: `${y}-${pad2(m + 1)}-${pad2(last)}`,
  }
}

const initialMonth = monthBounds(now)
const chartDateStart = ref(initialMonth.start)
const chartDateEnd = ref(initialMonth.end)
const chartStartInput = useTemplateRef<{ inputsRef?: Array<{ $el?: HTMLElement }> } | null>('chartStartInput')
const chartEndInput = useTemplateRef<{ inputsRef?: Array<{ $el?: HTMLElement }> } | null>('chartEndInput')

function bindChartDate(model: Ref<string>) {
  return computed({
    get: () => parsePickerValue(model.value),
    set: (value: DateValue | null | undefined) => {
      const next = serializePickerValue(value)
      if (next) model.value = next
    },
  })
}

const chartStartValue = bindChartDate(chartDateStart)
const chartEndValue = bindChartDate(chartDateEnd)

async function loadServerSummary() {
  summaryLoading.value = true
  summaryError.value = null
  try {
    const { start, end } = monthBounds()
    const summary = await financeRepository.dashboard(start, end)
    serverSummary.value = summary
    // The chart's default range equals the month-to-date summary range, so
    // reuse the same payload instead of firing a second identical request on
    // first load. When the ranges differ the caller fetches the chart range.
    if (chartRange.value.start === start && chartRange.value.end === end) {
      chartSummary.value = summary
    }
    return { start, end }
  }
  catch (error: unknown) {
    summaryError.value = apiErrorMessage(error, t('api.somethingWentWrong'))
    return null
  }
  finally {
    summaryLoading.value = false
  }
}

async function loadChartSummary() {
  chartLoading.value = true
  try {
    const { start, end } = chartRange.value
    chartSummary.value = await financeRepository.dashboard(start, end, 'dashboard-chart')
  }
  finally {
    chartLoading.value = false
  }
}

/** First-load path: one dashboard request covers both the KPI/summary panel and
 *  the chart. A second request only happens when the chart range was changed
 *  before load finished. */
async function loadDashboard() {
  chartLoading.value = true
  const serverRange = await loadServerSummary()
  const matched = serverRange
    && chartRange.value.start === serverRange.start
    && chartRange.value.end === serverRange.end
  if (matched) {
    chartLoading.value = false
    return
  }
  await loadChartSummary()
}

onMounted(() => {
  void loadDashboard()
})

const chartRange = computed(() => {
  const start = chartDateStart.value || initialMonth.start
  const end = chartDateEnd.value || initialMonth.end
  return { start, end }
})

watch([chartDateStart, chartDateEnd], () => {
  void loadChartSummary()
})

// Exactly four KPI cards (title + value only — no hint/description line).
const kpiCards = computed(() => {
  const summary = serverSummary.value
  return [
    {
      key: 'salesToday',
      title: t('app.dashboard.salesToday'),
      value: summary ? String(summary.salesToday) : '—',
    },
    {
      key: 'income',
      title: t('app.dashboard.income'),
      value: summary ? money(summary.income) : '—',
    },
    {
      key: 'expense',
      title: t('app.dashboard.expense'),
      value: summary ? money(summary.expense) : '—',
    },
    {
      key: 'debt',
      title: t('app.dashboard.outstandingDebt'),
      value: summary ? money(summary.customerDebt + summary.supplierDebt) : '—',
    },
  ]
})

/**
 * Income / Expenses / Customer Debt / Supplier Debt line chart.
 *
 * - Income & Expenses aggregate the Finance Report cash ledger per bucket
 *   (sum). Debt is the outstanding customer/supplier debt at the END of
 *   each bucket (last day's value — never a sum of daily balances).
 * - Buckets adapt to the range: daily ≤ 31 points, weekly ≤ ~4 months,
 *   monthly beyond, keeping the x-axis readable on every width.
 * - Line colors are theme-independent (500-weight palette) so they hold
 *   accessible contrast in light and dark mode and match the legend.
 */
const LINE_SERIES = [
  { key: 'income', color: '#3b82f6' },
  { key: 'expense', color: '#f97316' },
  { key: 'debt', color: '#a855f7' },
  { key: 'supplierDebt', color: '#14b8a6' },
] as const

type ChartRow = { date: string, income: number, expense: number, debt: number, supplierDebt: number }

/** Guard: chart data must never be NaN/Infinity/undefined. */
const safeAmount = (value: unknown) => {
  const n = Number(value)
  return Number.isFinite(n) ? n : 0
}

/** Monday-based ISO week start (YYYY-MM-DD), used for weekly bucketing. */
function weekStart(date: string): string {
  const d = new Date(`${date}T00:00:00Z`)
  if (Number.isNaN(d.getTime())) return date
  d.setUTCDate(d.getUTCDate() - ((d.getUTCDay() + 6) % 7))
  return d.toISOString().slice(0, 10)
}

function bucketRows(rows: ChartRow[]): Array<{ label: string, tip: string, income: number, expense: number, debt: number, supplierDebt: number }> {
  if (rows.length === 0) return []
  const mode = rows.length <= 31 ? 'day' : rows.length <= 120 ? 'week' : 'month'
  const buckets = new Map<string, { label: string, tip: string, income: number, expense: number, debt: number, supplierDebt: number }>()
  for (const row of rows) {
    const key = mode === 'day' ? row.date : mode === 'month' ? row.date.slice(0, 7) : weekStart(row.date)
    let bucket = buckets.get(key)
    if (!bucket) {
      // Full-date tooltip line; weekly buckets show their date span.
      const tip = mode === 'day'
        ? formatDate(row.date)
        : mode === 'month'
          ? formatDate(`${key}-01`).replace(/\s*[—-]\s*$/, '')
          : `${formatDate(key)} – ${formatDate(row.date)}`
      bucket = { label: mode === 'day' ? row.date.slice(5) : key.slice(mode === 'month' ? 2 : 5), tip, income: 0, expense: 0, debt: 0, supplierDebt: 0 }
      buckets.set(key, bucket)
    }
    bucket.income += safeAmount(row.income)
    bucket.expense += safeAmount(row.expense)
    // Debt balances = value at bucket end (rows are contiguous ascending days).
    bucket.debt = safeAmount(row.debt)
    bucket.supplierDebt = safeAmount(row.supplierDebt)
  }
  return [...buckets.values()]
}

const chartOption = computed<EChartsCoreOption>(() => {
  const summary = chartSummary.value
  const rows: ChartRow[] = (summary?.incomeByDay || []).map((row, i) => ({
    date: row.date,
    income: safeAmount(summary?.incomeByDay?.[i]?.amount),
    expense: safeAmount(summary?.expenseByDay?.[i]?.amount),
    debt: safeAmount(summary?.debtByDay?.[i]?.amount),
    supplierDebt: safeAmount(summary?.supplierDebtByDay?.[i]?.amount),
  }))
  const buckets = bucketRows(rows)
  const names = {
    income: t('app.dashboard.income'),
    expense: t('app.dashboard.expense'),
    debt: t('app.dashboard.customerDebt'),
    supplierDebt: t('app.dashboard.supplierDebt'),
  }
  return {
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'line' },
      formatter: (params: unknown) => {
        const list = Array.isArray(params) ? params : [params]
        const index = (list[0] as { dataIndex?: number } | undefined)?.dataIndex ?? 0
        const bucket = buckets[index]
        if (!bucket) return ''
        const line = (name: string, color: string, value: number) => `<div style="display:flex;align-items:center;gap:6px;justify-content:space-between">`
            + `<span style="display:inline-block;width:8px;height:8px;border-radius:2px;background:${color}"></span>`
            + `<span style="margin-right:12px">${name}</span><b>${money(value)}</b></div>`
        return `<div style="font-weight:600;margin-bottom:4px">${bucket.tip}</div>`
          + line(names.income, LINE_SERIES[0].color, bucket.income)
          + line(names.expense, LINE_SERIES[1].color, bucket.expense)
          + line(names.debt, LINE_SERIES[2].color, bucket.debt)
          + line(names.supplierDebt, LINE_SERIES[3].color, bucket.supplierDebt)
      },
    },
    legend: { bottom: 0, icon: 'plain', itemWidth: 14, itemHeight: 2 },
    grid: { left: 8, right: 12, top: 32, bottom: 36, containLabel: true },
    xAxis: {
      type: 'category',
      data: buckets.map(b => b.label),
      axisLabel: { hideOverlap: true },
    },
    yAxis: {
      type: 'value',
      // Start at zero: money series are nonnegative by construction.
      min: 0,
      splitLine: { lineStyle: { opacity: 0.4 } },
      axisLabel: { formatter: (value: number) => formatCompact(value) },
    },
    series: LINE_SERIES.map(({ key, color }) => ({
      name: names[key],
      type: 'line',
      data: buckets.map(b => b[key]),
      itemStyle: { color },
      lineStyle: { width: 2 },
      smooth: true,
      // No data labels on the chart — values stay in the hover tooltip.
      showSymbol: false,
    })),
  }
})

/** Empty state: nothing at all (no income, expense or debt) in the range. */
const chartEmpty = computed(() => {
  const summary = chartSummary.value
  const rows = summary?.incomeByDay || []
  if (rows.length === 0) return true
  const sum = (list: Array<{ amount: number }> | undefined) => (list || []).reduce((acc, r) => acc + safeAmount(r.amount), 0)
  return (
    sum(summary?.incomeByDay) === 0
    && sum(summary?.expenseByDay) === 0
    && sum(summary?.debtByDay) === 0
    && sum(summary?.supplierDebtByDay) === 0
  )
})

type SummaryRow = { label: string, value: string }

/**
 * Business Summary rows: financial rows follow the SELECTED chart range (the
 * chart payload carries the period totals and end-of-period balances), stock
 * rows are the all-time snapshot. No section labels; "—" while loading.
 */
const summaryRows = computed<SummaryRow[]>(() => {
  const summary = chartSummary.value ?? serverSummary.value
  const dash = '—'
  const row = (label: string, value?: string): SummaryRow => ({ label, value: summary ? value ?? dash : dash })
  // Balance at the END of the selected range (last bucket), not a sum.
  const endBalance = (list?: Array<{ amount: number }>) => {
    const rows = list || []
    return rows.length ? safeAmount(rows[rows.length - 1]!.amount) : undefined
  }
  return [
    row(t('app.dashboard.income'), summary ? money(summary.income) : undefined),
    row(t('app.dashboard.expense'), summary ? money(summary.expense) : undefined),
    // Cash basis: income - expense (both from the same Finance ledger).
    row(t('app.dashboard.netCash'), summary ? money(Number(summary.income) - Number(summary.expense)) : undefined),
    row(t('app.dashboard.customerDebt'), summary ? money(endBalance(summary.debtByDay) ?? summary.customerDebt) : undefined),
    row(t('app.dashboard.supplierDebt'), summary ? money(endBalance(summary.supplierDebtByDay) ?? summary.supplierDebt) : undefined),
    row(t('app.dashboard.productsTotal'), summary ? String(summary.productsTotal) : undefined),
    row(t('app.dashboard.lowStock'), summary ? String(summary.lowStockCount) : undefined),
    row(t('app.dashboard.outOfStock'), summary ? String(summary.outOfStockCount) : undefined),
    row(t('app.dashboard.damageLoss'), summary ? money(summary.damageLoss) : undefined),
  ]
})
/** Card header range caption, DD-MM-YYYY, from the selected chart range. */
const summaryRangeLabel = computed(() => {
  const ddmmyyyy = (iso: string) => {
    const [y, m, d] = iso.split('-')
    return `${d}-${m}-${y}`
  }
  return `(${ddmmyyyy(chartRange.value.start)} → ${ddmmyyyy(chartRange.value.end)})`
})

function refresh() {
  void loadDashboard()
}
</script>

<template>
  <div class="flex h-full min-h-0 min-w-0 flex-1 flex-col gap-3 overflow-y-auto p-3">
    <DashboardAppWelcomeBanner />

    <DashboardAppKpiSection :cards="kpiCards" :loading="summaryLoading" @refresh="refresh" />

    <div class="grid min-h-0 flex-1 grid-cols-1 gap-3 lg:grid-cols-3">
      <UCard
class="min-w-0 lg:col-span-2"
        :ui="{ root: 'flex flex-col min-h-0', body: 'flex min-h-0 flex-1 flex-col p-3 sm:p-3' }">
        <template #header>
          <div class="flex flex-wrap items-center justify-between gap-2">
            <p class="text-sm font-medium text-highlighted">{{ t('app.dashboard.chartTitle') }}</p>
            <div class="flex items-center gap-1.5">
              <UInputDate
                ref="chartStartInput"
                v-model="chartStartValue"
                size="xs"
                color="neutral"
                variant="outline"
                :max-value="chartEndValue"
                :aria-label="t('app.fields.startDate')"
              >
                <template #trailing>
                  <UPopover
                    :reference="chartStartInput?.inputsRef?.[0]?.$el"
                    :content="datePickerPopoverContent"
                  >
                    <UButton
                      color="neutral"
                      variant="link"
                      size="xs"
                      icon="i-lucide-calendar"
                      class="px-0 text-muted"
                      :aria-label="t('app.fields.startDate')"
                    />
                    <template #content>
                      <UCalendar v-model="chartStartValue" class="p-2" :max-value="chartEndValue" />
                    </template>
                  </UPopover>
                </template>
              </UInputDate>
              <UIcon name="i-lucide-arrow-right" class="size-3.5 shrink-0 text-muted" />
              <UInputDate
                ref="chartEndInput"
                v-model="chartEndValue"
                size="xs"
                color="neutral"
                variant="outline"
                :min-value="chartStartValue"
                :aria-label="t('app.ui.date')"
              >
                <template #trailing>
                  <UPopover
                    :reference="chartEndInput?.inputsRef?.[0]?.$el"
                    :content="datePickerPopoverContent"
                  >
                    <UButton
                      color="neutral"
                      variant="link"
                      size="xs"
                      icon="i-lucide-calendar"
                      class="px-0 text-muted"
                      :aria-label="t('app.ui.date')"
                    />
                    <template #content>
                      <UCalendar v-model="chartEndValue" class="p-2" :min-value="chartStartValue" />
                    </template>
                  </UPopover>
                </template>
              </UInputDate>
            </div>
          </div>
        </template>
        <div v-if="chartLoading" class="grid min-h-[240px] flex-1 place-items-center text-sm text-muted">
          {{ t('common.loading') }}
        </div>
        <!-- min-h keeps the chart readable on stacked small screens; flex-1 fills
             the remaining viewport height on desktop (autoresize handles resizes). -->
        <div v-else-if="chartEmpty" class="grid min-h-[240px] flex-1 place-items-center text-sm text-muted">
          {{ t('app.dashboard.noFinanceInRange') }}
        </div>
        <div v-else class="min-h-[240px] flex-1">
          <LazyDashboardChart :option="chartOption" :aria-label="t('app.dashboard.chartTitle')" />
        </div>
      </UCard>

      <UCard class="min-w-0" :ui="{ root: 'flex flex-col min-h-0', body: 'flex min-h-0 flex-1 flex-col p-3 sm:p-3' }">
        <template #header>
          <p class="text-sm font-medium text-highlighted">
            {{ t('app.dashboard.summaryTitle') }}
            <span class="font-normal text-muted">{{ summaryRangeLabel }}</span>
          </p>
        </template>
        <p v-if="summaryError" class="text-xs text-error">{{ summaryError }}</p>
        <!-- Flat metric rows (no section labels); scrolls inside the panel
             when the list is long. -->
        <div class="min-h-0 flex-1 overflow-y-auto pr-1">
          <ul class="space-y-1.5">
            <li
v-for="row in summaryRows"
:key="row.label"
              class="flex items-center justify-between gap-2 border-b border-default pb-1.5 text-sm last:border-0 last:pb-0">
              <span class="text-muted">{{ row.label }}</span>
              <span class="font-medium tabular-nums text-highlighted">{{ row.value }}</span>
            </li>
          </ul>
        </div>
      </UCard>
    </div>
  </div>
</template>
