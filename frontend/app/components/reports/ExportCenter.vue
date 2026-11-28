<script setup lang="ts">
import { useEntityRepository } from '~/repositories/index'
import { downloadSystemExport, type SystemReportScope } from '~/utils/export/table'
import { apiErrorMessage } from '~/utils/api/errors'
import type { AppRecord } from '~/config/admin-seed'

const props = defineProps<{ partyId?: string, partyKind?: 'customer' | 'supplier', partyName?: string }>()
const auth = useAuthStore()
const repo = useEntityRepository()
const open = ref(false)
const busy = ref(false)
const loading = ref(false)
const error = ref('')
const scope = ref<SystemReportScope>(props.partyKind || 'all')
const periodId = ref('custom')
const start = ref('')
const end = ref('')
const periods = ref<AppRecord[]>([])
const parties = ref<AppRecord[]>([])
const partyId = ref(props.partyId || '')
const search = ref('')
const toast = useToast()

const definitions: Array<{ value: SystemReportScope, label: string, permissions: string[] }> = [
  { value: 'all', label: 'Whole system', permissions: ['report.sales', 'report.purchase', 'report.customer_debt', 'report.supplier_debt', 'report.finance', 'stock.view', 'customer.view', 'supplier.view', 'category.view', 'brand.view', 'uom.view'] },
  { value: 'sales', label: 'Sales & returns', permissions: ['report.sales'] },
  { value: 'purchases', label: 'Purchases & returns', permissions: ['report.purchase'] },
  { value: 'receivables', label: 'Accounts Receivable', permissions: ['report.customer_debt'] },
  { value: 'payables', label: 'Accounts Payable', permissions: ['report.supplier_debt'] },
  { value: 'payments', label: 'Payments', permissions: ['report.finance'] },
  { value: 'expenses', label: 'Expenses', permissions: ['report.finance'] },
  { value: 'inventory', label: 'Inventory movements', permissions: ['stock.view'] },
  { value: 'customer', label: 'Customer history', permissions: ['customer.view', 'report.sales', 'report.customer_debt', 'report.finance'] },
  { value: 'supplier', label: 'Supplier history', permissions: ['supplier.view', 'report.purchase', 'report.supplier_debt', 'report.finance'] },
]
const scopes = computed(() => definitions.filter(item => (!props.partyKind || item.value === props.partyKind)
  && item.permissions.every(permission => auth.canAccessPage(permission))))
const isParty = computed(() => scope.value === 'customer' || scope.value === 'supplier')
const selectedPeriod = computed(() => periods.value.find(row => row.id === periodId.value))
const periodItems = computed(() => [
  { value: 'custom', label: 'Custom date range' },
  ...periods.value.map(row => ({ value: String(row.id), label: `${row.name || row.period_name} · ${row.startDate || row.start_date} → ${row.endDate || row.end_date} · ${row.status}` })),
])
const partyItems = computed(() => {
  const items = parties.value.map(row => ({ value: String(row.id), label: `${row.name}${row.code ? ` (${row.code})` : ''}` }))
  if (props.partyId && !items.some(item => item.value === props.partyId)) items.unshift({ value: props.partyId, label: props.partyName || props.partyId })
  return items
})
const valid = computed(() => scopes.value.some(item => item.value === scope.value)
  && (periodId.value !== 'custom' || (start.value && end.value && start.value <= end.value))
  && (!isParty.value || partyId.value))

async function loadPeriods() {
  if (!auth.canAccessPage('report.finance')) return
  const rows: AppRecord[] = []
  let page = 1
  while (true) {
    const result = await repo.list('accountingPeriods', { page, limit: 500 })
    rows.push(...result.items)
    if (!result.items.length || rows.length >= Number(result.meta?.total ?? rows.length)) break
    page += 1
  }
  periods.value = rows
}

let partyRequest = 0
async function loadParties() {
  const request = ++partyRequest
  if (!isParty.value || props.partyId) { loading.value = false; return }
  loading.value = true
  try {
    const result = await repo.list(scope.value === 'customer' ? 'customers' : 'suppliers', { q: search.value, page: 1, limit: 100 })
    if (request === partyRequest) parties.value = result.items
  }
  catch (err) { if (request === partyRequest) error.value = apiErrorMessage(err, 'Unable to load parties') }
  finally { if (request === partyRequest) loading.value = false }
}

watch(open, async (value) => {
  if (!value) return
  error.value = ''
  if (!scopes.value.some(item => item.value === scope.value)) scope.value = scopes.value[0]?.value || 'all'
  try { await Promise.all([loadPeriods(), loadParties()]) }
  catch (err) { error.value = apiErrorMessage(err, 'Unable to load accounting periods') }
})
watch(scope, () => { partyId.value = props.partyKind === scope.value ? props.partyId || '' : ''; parties.value = []; void loadParties() })
watch(() => [props.partyId, props.partyKind], () => {
  scope.value = props.partyKind || scopes.value[0]?.value || 'all'
  partyId.value = props.partyId || ''
})
watch(search, (_value, _oldValue, onCleanup) => {
  const timer = setTimeout(() => void loadParties(), 250)
  onCleanup(() => clearTimeout(timer))
})

async function download(format: 'xlsx' | 'pdf') {
  if (!valid.value || busy.value) return
  busy.value = true
  error.value = ''
  try {
    await downloadSystemExport({
      scope: scope.value, format,
      ...(periodId.value === 'custom' ? { start_date: start.value.slice(0, 10), end_date: end.value.slice(0, 10) } : { period_id: periodId.value }),
      ...(scope.value === 'customer' ? { customer_id: partyId.value } : {}),
      ...(scope.value === 'supplier' ? { supplier_id: partyId.value } : {}),
    })
    toast.add({ title: 'Report downloaded', color: 'success' })
  }
  catch (err) { error.value = apiErrorMessage(err, 'Export failed') }
  finally { busy.value = false }
}
</script>

<template>
  <UButton
    v-if="scopes.length"
    icon="i-lucide-folder-down"
    color="neutral"
    variant="soft"
    size="sm"
    @click="open = true"
  >
    Report &amp; Export Center
  </UButton>
  <CommonAppDialog
    v-model:open="open"
    title="Report & Export Center"
    icon="i-lucide-folder-down"
    size="lg"
    :loading="busy"
  >
    <div class="space-y-5">
      <p class="text-sm text-muted">Generate a general report and detailed histories with the same company letterhead as your invoice.</p>
      <UFormField label="Report">
        <USelect
          v-model="scope"
          :items="scopes"
          class="w-full"
          :disabled="busy || Boolean(props.partyId)"
          aria-label="Report"
        />
      </UFormField>
      <UFormField v-if="isParty" :label="scope === 'customer' ? 'Customer' : 'Supplier'">
        <USelectMenu
          v-model="partyId"
          v-model:search-term="search"
          :items="partyItems"
          value-key="value"
          :loading="loading"
          :disabled="busy || Boolean(props.partyId)"
          class="w-full"
          :aria-label="scope === 'customer' ? 'Customer' : 'Supplier'"
        />
      </UFormField>
      <UFormField label="Accounting period">
        <USelect
          v-model="periodId"
          :items="periodItems"
          class="w-full"
          :disabled="busy"
          aria-label="Accounting period"
        />
      </UFormField>
      <UFormField v-if="periodId === 'custom'" label="Date range" :error="start && end && start > end ? 'Start date must be before end date' : undefined">
        <CommonAppDateRangeFilter
          v-model:start="start"
          v-model:end="end"
          granularity="day"
          label="Report date range"
          inline
          :disabled="busy"
        />
      </UFormField>
      <p v-else-if="selectedPeriod" class="text-sm text-muted">{{ selectedPeriod.startDate || selectedPeriod.start_date }} → {{ selectedPeriod.endDate || selectedPeriod.end_date }}</p>
      <div class="rounded-lg border border-default p-3 text-sm text-muted space-y-1">
        <p>Excel: one workbook, with a general summary and a sheet for each dataset.</p>
            <p>PDF: one ZIP containing A4 portrait reports only, including customer and supplier reports. Dates use Cambodia time. Closed periods remain available.</p>
        <p>AR/AP balances are current for documents created in the selected period. They are not historical closing balances.</p>
        <p v-if="scope === 'all'">Whole system also includes current inventory, customers, suppliers, categories, brands, UOMs and product UOM prices.</p>
      </div>
      <p v-if="error" role="alert" class="text-sm text-error">{{ error }}</p>
    </div>
    <template #footer>
      <div class="flex flex-wrap justify-end gap-2">
        <UButton
          icon="i-lucide-file-text"
          color="neutral"
          variant="outline"
          :loading="busy"
          :disabled="!valid || busy"
          @click="download('pdf')"
        >Download PDF reports</UButton>
        <UButton
          icon="i-lucide-file-spreadsheet"
          :loading="busy"
          :disabled="!valid || busy"
          @click="download('xlsx')"
        >Export Excel</UButton>
      </div>
    </template>
  </CommonAppDialog>
</template>
