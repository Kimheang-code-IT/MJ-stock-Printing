<script setup lang="ts">
import type { DropdownMenuItem } from '@nuxt/ui'
import { useAppHeader } from '~/composables/layout/useAppHeader'
import { useConfirm } from '~/composables/common/useConfirm'
import { usePageSeo } from '~/composables/usePageSeo'
import {
  emptyModuleRecord,
  statusColor,
  useModuleLabel,
  useModuleRoute,
} from '~/composables/module/useModule'
import type { AppRecord } from '~/config/admin-seed'
import { useModuleRecordChrome } from '~/composables/module/useModuleRecordChrome'
import { normalizePermissionRows, permissionRowsToFlatKeys } from '~/utils/role/permissions'
import type { AppRolePermissionRow } from '~/types/mj/entities'
import { documentSequencePreview, documentSequenceTypeLabel, documentSequenceTypeOptions, normalizeDocumentSequenceType } from '~/utils/document-sequences'
import { apiErrorMessage, apiFieldErrors, camelCaseFieldKey, isApiErrorHandled, registerInlineFieldErrorConsumer } from '~/utils/api/errors'
import { canHardDeleteRecord } from '~/utils/module/row-actions'
import {
  moduleDocumentLineActionKey,
  moduleDocumentTabs,
  RELATED_FIELD_KEY,
} from '~/utils/module/document-tabs'

const { module, isCreate, recordId, route } = useModuleRoute()
const store = useAppDataStore()
const auth = useAuthStore()
const { t } = useI18n()
const toast = useToast()
const { moduleTitle, moduleSingular } = useModuleLabel()
const { setBreadcrumbs, setBadges, clear } = useAppHeader()
const { confirm } = useConfirm()

const saving = ref(false)
const loadingRecord = ref(false)
const activeTab = ref('general')
const model = ref<AppRecord>({ id: '' } as AppRecord)
const originalModel = ref<AppRecord | null>(null)
const notFound = ref(false)
let loadGeneration = 0

/** Inline per-field validation messages (shown on the field, never a toast). */
const fieldErrors = reactive<Record<string, string>>({})
function clearFieldErrors() {
  for (const key of Object.keys(fieldErrors)) Reflect.deleteProperty(fieldErrors, key)
}
function clearFieldError(key: string) {
  if (fieldErrors[key]) Reflect.deleteProperty(fieldErrors, key)
}
/** Merge backend field_errors, mapping snake_case keys onto the form's keys. */
function applyFieldErrors(errors: Record<string, string>) {
  for (const [key, message] of Object.entries(errors)) {
    if (!fieldErrors[key]) fieldErrors[key] = message
    const camel = camelCaseFieldKey(key)
    if (camel !== key && !fieldErrors[camel]) fieldErrors[camel] = message
  }
}
// While this form is mounted, useApi routes validation errors here (inline).
const releaseInlineFieldErrors = registerInlineFieldErrorConsumer()
onBeforeUnmount(releaseInlineFieldErrors)

const {
  currentUser,
  listTo,
  canNavigatePrevious,
  canNavigateNext,
  navigatePrevious,
  navigateNext,
  metaOwner,
  setChromeField,
} = useModuleRecordChrome({ module, isCreate, recordId, model })

function applyRoleMatrix() {
  if (module.value?.collection !== 'roles') return
  const rows = normalizePermissionRows(model.value.permissionRows as AppRolePermissionRow[] | undefined)
  model.value = {
    ...model.value,
    permissionRows: rows,
    permissionCount: permissionRowsToFlatKeys(rows).length,
  }
}

function applyLoadedRecord(record: AppRecord) {
  model.value = { ...record } as AppRecord
  originalModel.value = { ...record } as AppRecord
  notFound.value = false
  applyRoleMatrix()
}

async function load() {
  const generation = ++loadGeneration
  if (!module.value) return
  if (isCreate.value) {
    loadingRecord.value = false
    model.value = emptyModuleRecord(module.value) as AppRecord
    if (module.value.collection === 'documentSequences') {
      model.value.nextNumberPreview = documentSequencePreview(model.value)
    }
    originalModel.value = null
    notFound.value = false
    const query = route.query
    for (const [key, value] of Object.entries(query)) {
      if (key === 'status') continue
      if (typeof value === 'string' && value) model.value[key] = value
    }
    applyRoleMatrix()
    return
  }
  const found = store.get(module.value.collection, recordId.value)
  if (found) {
    loadingRecord.value = false
    applyLoadedRecord(found)
    // Period status can change in another cashier session; refresh before
    // exposing edit controls on an OPEN document from the local cache.
    if (module.value.collection !== 'accountingPeriods') return
  }
  // Not in cache: fetch through the repository.
  if (!import.meta.client) {
    loadingRecord.value = true
    return
  }
  loadingRecord.value = true
  notFound.value = false
  const record = await store.fetchOne(module.value.collection, recordId.value)
  if (generation !== loadGeneration) return
  loadingRecord.value = false
  if (record) {
    applyLoadedRecord(record)
    return
  }
  notFound.value = true
  model.value = emptyModuleRecord(module.value) as AppRecord
  originalModel.value = null
  applyRoleMatrix()
}

watch(
  [() => module.value?.path, recordId, isCreate, () => Boolean(module.value && store.get(module.value.collection, recordId.value))],
  () => { void load() },
  { immediate: true },
)

const title = computed(() => {
  if (!module.value) return ''
  if (isCreate.value) return t('app.ui.newEntity', { entity: moduleSingular(module.value) })
  const value = model.value[module.value.titleField]
  return module.value.collection === 'documentSequences'
    ? documentSequenceTypeLabel(value || moduleSingular(module.value))
    : String(value || moduleSingular(module.value))
})

/**
 * Product UOM tab: every conversion row mirrors the product's Base UOM in its
 * display column, so the table reads "No | Base UOM | Convert To UOM | Factor"
 * while the backend keeps ONE base UOM per product.
 */
watch(
  () => {
    if (module.value?.collection !== 'products') return null
    const current = model.value as Record<string, unknown> | null
    if (!current) return null
    return { baseUomId: current.baseUomId, rows: current.uomConversions }
  },
  (state) => {
    if (!state || !Array.isArray(state.rows)) return
    const base = store.list('uoms').find(uom => String(uom.id) === String(state.baseUomId || ''))
    const code = base ? String(base.code || base.name || '') : ''
    let changed = false
    const next = (state.rows as Record<string, unknown>[]).map((row) => {
      if (String(row.baseUom ?? '') === code) return row
      changed = true
      return { ...row, baseUom: code }
    })
    if (changed && model.value) {
      model.value = { ...model.value, uomConversions: next } as AppRecord
    }
  },
  { immediate: true },
)

watch([title, () => module.value, () => model.value.status], () => {
  if (!module.value) return
  setBreadcrumbs([
    { label: moduleTitle(module.value), to: module.value.path },
    { label: title.value },
  ])
  setBadges(model.value.status ? [{ label: String(model.value.status), color: statusColor(String(model.value.status)) }] : [])
}, { immediate: true })

onBeforeUnmount(clear)
usePageSeo({ title: () => title.value })

/**
 * The product document renders store-backed reference lists (category /
 * brand selects). The list page loads them; a direct detail URL must too,
 * otherwise those selects fall back to raw ids.
 */
watch(
  () => module.value?.collection,
  (collection) => {
    if (!import.meta.client || collection !== 'products') return
    void store.fetchList('brands')
    void store.fetchList('categories')
    void store.fetchList('uoms')
  },
  { immediate: true },
)

const related = computed(() => module.value && !isCreate.value ? store.related(module.value, model.value) : [])
/** Exact backend code for a document action (falls back to `{module}.{action}`). */
function moduleActionPermission(action: 'create' | 'edit' | 'delete'): string {
  const moduleConfig = module.value
  if (!moduleConfig) return ''
  const explicit = moduleConfig.actionPermissions?.[action]
  if (explicit) return explicit
  const prefix = moduleConfig.permission.replace(/\.(view|manage|access)$/, '')
  return prefix === moduleConfig.permission ? '' : `${prefix}.${action}`
}
const readOnly = computed(() => {
  if (!module.value) return true
  if (module.value.readOnly) return true
  if (module.value.collection === 'accountingPeriods' && !isCreate.value && model.value.status === 'CLOSED') return true
  // System Administrator keeps full access locked in the matrix, but the
  // signed-in super-admin can still edit description / other non-permission fields.
  return !auth.canAccessPage(moduleActionPermission(isCreate.value ? 'create' : 'edit'))
})
const canDeleteRecord = computed(() => {
  if (!module.value || isCreate.value || !model.value.id) return false
  if (!canHardDeleteRecord(module.value.collection)) return false
  if (module.value.collection === 'roles' && (model.value.isSystem || Number(model.value.userCount || 0) > 0)) return false
  return auth.canAccessPage(moduleActionPermission('delete'))
})

const tabs = computed(() => {
  if (!module.value) return []
  const base = moduleDocumentTabs(module.value, {
    isCreate: isCreate.value,
    includeRelated: related.value.length > 0,
    readOnlyKeys: module.value.collection === 'documentSequences' && !isCreate.value
      ? ['documentType']
      : module.value.collection === 'products' && !auth.canAccessPage('stock.adjust') ? ['openingStock'] : [],
  })
  if (module.value.collection !== 'documentSequences') return base
  const typeOptions = documentSequenceTypeOptions(store.list('documentSequences'))
  return base.map(tab => ({
    ...tab,
    sections: tab.sections.map(section => ({
      ...section,
      fields: section.fields.map((field) => {
        if (field.key !== 'documentType' || field.readOnly) return field
        return {
          ...field,
          type: 'select' as const,
          options: typeOptions,
          meta: { ...field.meta, creatable: true },
        }
      }),
    })),
  }))
})

watch(tabs, (value) => {
  if (!value.some(tab => tab.id === activeTab.value)) activeTab.value = value[0]?.id || 'general'
}, { immediate: true })

provide(moduleDocumentLineActionKey, () => {})

const moreItems = computed<DropdownMenuItem[][]>(() => {
  const items: DropdownMenuItem[] = []
  if (canDeleteRecord.value) {
    items.push({
      label: t('app.ui.delete'),
      icon: 'i-lucide-trash-2',
      onSelect: () => { void deleteRecord() },
    })
  }
  return items.length ? [items] : []
})

function setRolePermissions(rows: AppRolePermissionRow[]) {
  const normalized = normalizePermissionRows(rows)
  if (JSON.stringify(model.value.permissionRows || []) === JSON.stringify(normalized)) return
  model.value = {
    ...model.value,
    permissionRows: normalized,
    permissionCount: permissionRowsToFlatKeys(normalized).length,
  }
}

function setField(key: string, value: unknown) {
  const current = model.value[key]
  if (Object.is(current, value)) return
  if (key === 'roleId' && String(current ?? '') === String(value ?? '')) return
  model.value = { ...model.value, [key]: value } as AppRecord
  clearFieldError(key)
  recalculate()
}

function fieldValue(key: string) {
  if (key === RELATED_FIELD_KEY) return related.value
  // Record panels (e.g. party history) need the whole record.
  if (key === '__record') return model.value
  if (module.value?.tables?.some(table => table.key === key)) {
    return Array.isArray(model.value[key]) ? model.value[key] : []
  }
  return model.value[key]
}

function setFieldValue(key: string, value: unknown) {
  if (key === RELATED_FIELD_KEY) return
  if (key === 'permissionRows') {
    setRolePermissions(value as AppRolePermissionRow[])
    return
  }
  if (key === 'tags' || key === 'assignee' || key === 'attachments' || key === 'favorite') {
    setChromeField(key, value)
    return
  }
  if (module.value?.tables?.some(table => table.key === key) && Array.isArray(value)) {
    model.value = { ...model.value, [key]: value }
    clearFieldError(key)
    return
  }
  setField(key, value)
}

function recalculate() {
  if (!module.value) return
  if (module.value.collection === 'documentSequences') {
    model.value = {
      ...model.value,
      prefix: String(model.value.prefix || '').trimStart(),
      nextNumberPreview: documentSequencePreview(model.value),
    }
  }
}

async function save() {
  if (!module.value || readOnly.value) return
  clearFieldErrors()
  recalculate()
  const payload = { ...model.value }
  if (module.value.collection === 'accountingPeriods') {
    payload.periodName = String(payload.periodName || '').trim()
    if (String(payload.startDate || '') >= String(payload.endDate || '')) {
      fieldErrors.endDate = t('app.finance.periodRangeInvalid')
    }
  }
  if (module.value.collection === 'documentSequences') {
    payload.documentType = normalizeDocumentSequenceType(payload.documentType)
    payload.prefix = String(payload.prefix || '').trim()
    const sequenceYear = Number(payload.year)
    const paddingLength = Number(payload.paddingLength)
    payload.year = Number.isInteger(sequenceYear) && sequenceYear >= 1000 && sequenceYear <= 9999 ? sequenceYear : null
    payload.paddingLength = paddingLength
    payload.status = String(payload.status || 'ACTIVE').toUpperCase()
    payload.nextNumberPreview = documentSequencePreview(payload)

    if (!payload.documentType) fieldErrors.documentType = 'Document type is required.'
    if (!payload.prefix) fieldErrors.prefix = 'Prefix is required.'
    if (!Number.isInteger(paddingLength) || paddingLength <= 0) {
      fieldErrors.paddingLength = 'Padding Length must be a whole number greater than 0.'
    }
    if (!['ACTIVE', 'INACTIVE'].includes(String(payload.status))) {
      fieldErrors.status = 'Status must be ACTIVE or INACTIVE.'
    }
    const duplicate = store.list('documentSequences').find(row =>
      String(row.id) !== String(payload.id || '')
      && normalizeDocumentSequenceType(row.documentType) === payload.documentType,
    )
    if (duplicate && !fieldErrors.documentType) {
      fieldErrors.documentType = 'A document sequence already exists for this document type.'
    }
  }
  const missing = module.value.fields.filter((field) => {
    if (isCreate.value && field.hideOnCreate) return false
    if (!isCreate.value && field.createOnly) return false
    return field.required && !field.computed && !String(payload[field.key] ?? '').trim()
  })
  for (const field of missing) {
    if (!fieldErrors[field.key]) fieldErrors[field.key] = t('app.ui.fieldRequired')
  }
  if (module.value.collection === 'products') {
    const openingStock = Number(payload.openingStock ?? 0)
    if (!Number.isFinite(openingStock) || openingStock < 0) {
      fieldErrors.openingStock = 'Opening Stock must be zero or greater.'
    }
    // Spec §5.9 Pricing: the product sale price is required > 0.
    // (It lives on the product record, edited from the General tab.)
    if (!(Number(payload.salePrice ?? 0) > 0)) {
      fieldErrors.salePrice = t('app.stock.pricePositive')
    }
    // UOM tab: conversions need a Base UOM and a unique Convert To UOM per
    // row; the factor must be positive (1 Base UOM = Factor × Convert To UOM).
    const conversions = Array.isArray(payload.uomConversions)
      ? payload.uomConversions as Record<string, unknown>[]
      : []
    if (conversions.some(row => row && (row.toUomId || row.factor != null))) {
      if (!payload.baseUomId) {
        fieldErrors.baseUomId = 'Select a Base UOM before adding UOM conversions.'
      }
      const base = String(payload.baseUomId || '')
      const seen = new Set<string>()
      for (const row of conversions) {
        const to = String(row.toUomId || '')
        if (!to) {
          fieldErrors.uomConversions = 'Select the Convert To UOM in every row.'
          break
        }
        if (!(Number(row.factor) > 0)) {
          fieldErrors.uomConversions = 'The Factor must be greater than zero.'
          break
        }
        if (to === base) {
          fieldErrors.uomConversions = 'Convert To UOM must differ from the Base UOM.'
          break
        }
        if (seen.has(to)) {
          fieldErrors.uomConversions = 'Each Convert To UOM can be used only once.'
          break
        }
        seen.add(to)
      }
    }
  }
  // Validation errors render on the fields themselves — no toast.
  if (Object.keys(fieldErrors).length) return

  saving.value = true
  try {
    if (isCreate.value || !payload.id) {
      payload.createdAt ||= new Date().toISOString()
      payload.createdBy ||= String(currentUser.value?.name || 'Current User')
      payload.status ||= 'Active'
      payload.currency ||= 'USD'
    }
    await (isCreate.value || !payload.id
      ? store.createRemote(module.value.collection, payload)
      : store.updateRemote(module.value.collection, String(payload.id), payload))
    toast.add({ title: t('core.common.saved'), color: 'success' })
    await navigateTo(module.value.path)
  }
  catch (error: unknown) {
    // Server-side field errors render inline; other errors were toasted by useApi.
    applyFieldErrors(apiFieldErrors(error))
  }
  finally {
    saving.value = false
  }
}

async function deleteRecord() {
  if (!module.value || !canDeleteRecord.value || saving.value) return
  const ok = await confirm({
    kind: 'delete',
    titleKey: 'core.confirm.deleteTitle',
    description: t('core.actions.deleteConfirmNamed', { name: title.value }),
    confirmLabelKey: 'core.rowActions.delete',
    confirmColor: 'error',
  })
  if (!ok) return
  saving.value = true
  try {
    await store.deleteRemote(module.value.collection, [String(model.value.id)])
    toast.add({ title: t('core.actions.deletedItems', { n: 1 }), color: 'success' })
    await navigateTo(module.value.path)
  }
  catch (error: unknown) {
    if (!isApiErrorHandled(error)) {
      toast.add({
        title: apiErrorMessage(error, t('app.ui.deleteFailed')),
        color: 'error',
      })
    }
  }
  finally {
    saving.value = false
  }
}
</script>

<template>
  <template v-if="module">
    <DocumentAppDocumentPage
      :tabs="tabs"
      :active-tab="activeTab"
      :field-value="fieldValue"
      :set-field-value="setFieldValue"
      :pending="loadingRecord"
      :not-found="notFound"
      :field-errors="fieldErrors"
      :saving="saving"
      :read-only="readOnly"
      :can-save="!readOnly && !notFound && !loadingRecord"
      :is-create="isCreate"
      :confirm-save="true"
      :show-cancel="false"
      :show-tabs="tabs.length > 1"
      show-list-nav
      content-wide
      :can-navigate-previous="canNavigatePrevious"
      :can-navigate-next="canNavigateNext"
      :list-to="listTo"
      :meta-title="title"
      :meta-subtitle="moduleSingular(module)"
      :meta-icon="module.icon"
      :meta-owner="metaOwner"
      :meta-created-at="String(model.createdAt || '')"
      :meta-updated-at="String(model.updatedAt || '')"
      :more-items="moreItems"
      :can-export="false"
      @update:active-tab="activeTab = $event"
      @save="save()"
      @refresh="() => { void load() }"
      @navigate-previous="navigatePrevious"
      @navigate-next="navigateNext"
    >
      <template v-if="module.collection === 'accountingPeriods' && !isCreate && model.status === 'CLOSED'" #after-form>
        <UAlert
          color="warning"
          icon="i-lucide-lock-keyhole"
          :title="t('api.periodClosedTitle')"
          :description="t('api.closedPeriodReadOnly')"
        />
      </template>
    </DocumentAppDocumentPage>
  </template>
  <div v-else class="p-6 text-sm text-muted">{{ t('core.states.notFound') }}</div>
</template>
