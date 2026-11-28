-- =============================================================================
-- MJ Printing Management System - PostgreSQL schema (public schema)
-- =============================================================================
-- READ-ONLY REFERENCE SNAPSHOT of the REAL running database.
-- Exported with pg_dump --schema-only. This is NOT a migration and NOT a
-- design proposal - never apply it to a live database.
--
-- Source of truth: SQLAlchemy models (backend/app/modules/*/models.py) plus
-- the Alembic migrations (backend/alembic/versions/). Regenerate this file
-- whenever models or migrations change.
--
-- Generated : 2026-11-28
-- Alembic   : 0050_return_reversal
-- Tables    : 30 (public schema, includes alembic_version)
--
-- 0050 (business decision 2026-11): a recorded sale/purchase return can be
-- REVERSED BACK by privileged users - sale_returns / purchase_returns carry
-- reversed_at / reversed_by / reversal_reason; stock, refund/credit payments
-- and debt balances are compensated in one transaction.
-- 0049: sale lines snapshot the SELECTED sale UOM (sale_items.uom_code +
-- uom_factor); quantity stays in the product's base unit.
-- 0048: POS sale lines may be manual SERVICE rows - sale_items.product_id and
-- sale_return_items.product_id are nullable; description in product_name.
-- 0047: purchase service rows keep their nullable stock_transaction_items
-- support for history only - the purchase Services UI was removed 2026-11.
-- (0046 removed the batch/FIFO/expiration subsystem; 0045 removed the
-- accounting ledger subsystem.)
--
-- Regenerate (stack running):
--   docker exec mj-stock-management-db sh -c "pg_dump -U mj -d mj \
--     --schema-only --no-owner --no-privileges --schema=public -f /tmp/schema.sql"
--   docker cp mj-stock-management-db:/tmp/schema.sql docs/schema.sql
--
-- PostgreSQL database dump
--

\restrict LeRavaxVudIkOfk2P3C5kyztNWyUSn2s1n1MEuBbvC5jK2ajGf99IlpRQQ64yJI

-- Dumped from database version 16.14
-- Dumped by pg_dump version 16.14

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

--
-- Name: public; Type: SCHEMA; Schema: -; Owner: -
--

CREATE SCHEMA public;


--
-- Name: SCHEMA public; Type: COMMENT; Schema: -; Owner: -
--

COMMENT ON SCHEMA public IS 'standard public schema';


SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: accounting_periods; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.accounting_periods (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    period_name character varying(100) NOT NULL,
    start_date date NOT NULL,
    end_date date NOT NULL,
    status character varying(20) DEFAULT 'OPEN'::character varying NOT NULL,
    closed_by uuid,
    closed_at timestamp with time zone,
    created_by uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_periods_range CHECK ((start_date < end_date))
);


--
-- Name: alembic_version; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.alembic_version (
    version_num character varying(32) NOT NULL
);


--
-- Name: audit_logs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.audit_logs (
    id uuid NOT NULL,
    user_id uuid,
    action character varying(100) NOT NULL,
    module character varying(100) NOT NULL,
    entity_type character varying(100),
    entity_id uuid,
    old_values jsonb,
    new_values jsonb,
    ip_address character varying(64),
    user_agent text,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: brands; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.brands (
    id uuid NOT NULL,
    code character varying(50) NOT NULL,
    name character varying(200) NOT NULL,
    description text,
    logo_object_key character varying(500),
    status character varying(20) DEFAULT 'ACTIVE'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: categories; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.categories (
    id uuid NOT NULL,
    code character varying(50) NOT NULL,
    name character varying(200) NOT NULL,
    description text,
    status character varying(20) DEFAULT 'ACTIVE'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: customer_debts; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.customer_debts (
    id uuid NOT NULL,
    customer_id uuid NOT NULL,
    sale_id uuid NOT NULL,
    invoice_no character varying(50) NOT NULL,
    original_amount numeric(18,2) NOT NULL,
    paid_amount numeric(18,2) DEFAULT '0'::numeric NOT NULL,
    remaining_amount numeric(18,2) NOT NULL,
    due_date date,
    status character varying(20) DEFAULT 'UNPAID'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    currency character varying(10) DEFAULT 'USD'::character varying NOT NULL,
    exchange_rate numeric(18,6) DEFAULT '1'::numeric NOT NULL,
    CONSTRAINT ck_customer_debts_amounts_nonnegative CHECK (((original_amount >= (0)::numeric) AND (paid_amount >= (0)::numeric) AND (remaining_amount >= (0)::numeric)))
);


--
-- Name: customers; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.customers (
    id uuid NOT NULL,
    code character varying(50) NOT NULL,
    name character varying(200) NOT NULL,
    phone character varying(50),
    address text,
    note text,
    status character varying(20) DEFAULT 'ACTIVE'::character varying NOT NULL,
    is_walk_in boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: document_sequences; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.document_sequences (
    id uuid NOT NULL,
    document_type character varying(50) NOT NULL,
    prefix character varying(20) NOT NULL,
    next_number bigint NOT NULL,
    number_length integer NOT NULL,
    reset_type character varying(20),
    status character varying(20) DEFAULT 'ACTIVE'::character varying NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: expenses; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.expenses (
    id uuid NOT NULL,
    expense_date date NOT NULL,
    category character varying(100) NOT NULL,
    description text,
    reference character varying(100),
    amount numeric(18,2) NOT NULL,
    payment_method character varying(30),
    created_by uuid NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    currency character varying(10) DEFAULT 'USD'::character varying NOT NULL,
    exchange_rate numeric(18,6) DEFAULT '1'::numeric NOT NULL,
    CONSTRAINT ck_expenses_amount_nonnegative CHECK ((amount >= (0)::numeric))
);


--
-- Name: payments; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.payments (
    id uuid NOT NULL,
    payment_no character varying(50) NOT NULL,
    sale_id uuid,
    customer_id uuid,
    supplier_id uuid,
    payment_type character varying(40) NOT NULL,
    payment_method character varying(30) NOT NULL,
    amount numeric(18,2) NOT NULL,
    reference_no character varying(100),
    note text,
    created_by uuid NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    customer_debt_id uuid,
    supplier_debt_id uuid,
    currency character varying(3),
    exchange_rate numeric(18,6),
    document_currency character varying(3),
    tendered_currency character varying(3),
    tendered_amount numeric(18,2),
    reversal_of_id uuid,
    reversed_at timestamp with time zone,
    reversed_by uuid,
    reversal_reason text,
    CONSTRAINT ck_payments_amount_sign CHECK (((reversal_of_id IS NOT NULL) OR (amount >= (0)::numeric))),
    CONSTRAINT ck_payments_exchange_rate_positive CHECK (((exchange_rate IS NULL) OR (exchange_rate > (0)::numeric)))
);


--
-- Name: permissions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.permissions (
    id uuid NOT NULL,
    code character varying(100) NOT NULL,
    module character varying(100) NOT NULL,
    action character varying(100) NOT NULL,
    description text
);


--
-- Name: product_uom_prices; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.product_uom_prices (
    id uuid NOT NULL,
    product_id uuid NOT NULL,
    uom_id uuid NOT NULL,
    factor_to_base numeric(30,12) DEFAULT '1'::numeric NOT NULL,
    sale_price numeric(18,2) DEFAULT 0.00 NOT NULL,
    is_default_sale boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_product_uom_prices_factor_positive CHECK ((factor_to_base > (0)::numeric))
);


--
-- Name: products; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.products (
    id uuid NOT NULL,
    sku character varying(100),
    name character varying(200) NOT NULL,
    category_id uuid,
    cost_price numeric(18,2) DEFAULT '0'::numeric NOT NULL,
    selling_price numeric(18,2) NOT NULL,
    minimum_stock numeric(18,4) DEFAULT '0'::numeric NOT NULL,
    image_object_key character varying(500),
    status character varying(20) DEFAULT 'ACTIVE'::character varying NOT NULL,
    note text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    brand_id uuid,
    supplier_id uuid,
    base_uom_id uuid,
    purchase_uom_id uuid,
    sale_uom_id uuid
);


--
-- Name: purchase_return_items; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.purchase_return_items (
    id uuid NOT NULL,
    purchase_return_id uuid NOT NULL,
    stock_transaction_item_id uuid NOT NULL,
    product_id uuid NOT NULL,
    quantity numeric(18,4) NOT NULL,
    unit_cost numeric(18,2) NOT NULL,
    line_refund numeric(18,2) NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: purchase_returns; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.purchase_returns (
    id uuid NOT NULL,
    return_no character varying(50) NOT NULL,
    stock_transaction_id uuid NOT NULL,
    supplier_id uuid,
    return_date timestamp with time zone NOT NULL,
    refund_amount numeric(18,2) NOT NULL,
    debt_reduction numeric(18,2) DEFAULT 0.00 NOT NULL,
    credit_amount numeric(18,2) DEFAULT 0.00 NOT NULL,
    reason text NOT NULL,
    created_by uuid NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    reversed_at timestamp with time zone,
    reversed_by uuid,
    reversal_reason text,
    CONSTRAINT ck_purchase_returns_refund_nonnegative CHECK ((refund_amount >= (0)::numeric))
);


--
-- Name: role_permissions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.role_permissions (
    role_id uuid NOT NULL,
    permission_id uuid NOT NULL
);


--
-- Name: roles; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.roles (
    id uuid NOT NULL,
    name character varying(100) NOT NULL,
    description text,
    is_system boolean DEFAULT false NOT NULL,
    status character varying(20) DEFAULT 'ACTIVE'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: sale_items; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.sale_items (
    id uuid NOT NULL,
    sale_id uuid NOT NULL,
    product_id uuid,
    product_name character varying(200) NOT NULL,
    sku character varying(100),
    quantity numeric(18,4) NOT NULL,
    unit_price numeric(18,2) NOT NULL,
    unit_cost numeric(18,2) NOT NULL,
    line_total numeric(18,2) NOT NULL,
    returned_quantity numeric(18,4) DEFAULT '0'::numeric NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    height numeric(18,4),
    width numeric(18,4),
    area_m2 numeric(18,4),
    uom_code character varying(20),
    uom_factor numeric(18,6)
);


--
-- Name: sale_return_items; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.sale_return_items (
    id uuid NOT NULL,
    sale_return_id uuid NOT NULL,
    sale_item_id uuid NOT NULL,
    product_id uuid,
    quantity numeric(18,4) NOT NULL,
    refund_amount numeric(18,2) NOT NULL,
    restock boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: sale_returns; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.sale_returns (
    id uuid NOT NULL,
    return_no character varying(50) NOT NULL,
    sale_id uuid NOT NULL,
    return_date timestamp with time zone NOT NULL,
    refund_amount numeric(18,2) NOT NULL,
    reason text NOT NULL,
    created_by uuid NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    reversed_at timestamp with time zone,
    reversed_by uuid,
    reversal_reason text,
    CONSTRAINT ck_sale_returns_refund_nonnegative CHECK ((refund_amount >= (0)::numeric))
);


--
-- Name: sales; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.sales (
    id uuid NOT NULL,
    invoice_no character varying(50) NOT NULL,
    customer_id uuid NOT NULL,
    sale_date timestamp with time zone NOT NULL,
    subtotal numeric(18,2) NOT NULL,
    grand_total numeric(18,2) NOT NULL,
    paid_amount numeric(18,2) DEFAULT '0'::numeric NOT NULL,
    debt_amount numeric(18,2) DEFAULT '0'::numeric NOT NULL,
    payment_status character varying(20) NOT NULL,
    sale_status character varying(20) DEFAULT 'COMPLETED'::character varying NOT NULL,
    cashier_id uuid NOT NULL,
    note text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    delivery_price numeric(18,2) DEFAULT 0 NOT NULL,
    currency character varying(10) DEFAULT 'USD'::character varying NOT NULL,
    exchange_rate numeric(18,6) DEFAULT '1'::numeric NOT NULL,
    idempotency_key character varying(64),
    CONSTRAINT ck_sales_amounts_nonnegative CHECK (((grand_total >= (0)::numeric) AND (paid_amount >= (0)::numeric) AND (debt_amount >= (0)::numeric)))
);


--
-- Name: stock_balances; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.stock_balances (
    product_id uuid NOT NULL,
    quantity numeric(18,4) DEFAULT '0'::numeric NOT NULL,
    average_cost numeric(18,2) DEFAULT '0'::numeric NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: stock_movements; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.stock_movements (
    id uuid NOT NULL,
    product_id uuid NOT NULL,
    movement_type character varying(30) NOT NULL,
    quantity_delta numeric(18,4) NOT NULL,
    unit_cost numeric(18,2) NOT NULL,
    reference_type character varying(30) NOT NULL,
    reference_id uuid NOT NULL,
    document_no character varying(50),
    note text,
    created_by uuid NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: stock_transaction_items; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.stock_transaction_items (
    id uuid NOT NULL,
    stock_transaction_id uuid NOT NULL,
    product_id uuid,
    quantity numeric(18,4) NOT NULL,
    unit_cost numeric(18,2) NOT NULL,
    system_quantity numeric(18,4),
    actual_quantity numeric(18,4),
    reason text,
    line_total numeric(18,2) NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    returned_quantity numeric(18,4) DEFAULT '0'::numeric NOT NULL,
    height numeric(18,4),
    width numeric(18,4),
    area_m2 numeric(18,4),
    description character varying(255)
);


--
-- Name: stock_transactions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.stock_transactions (
    id uuid NOT NULL,
    document_no character varying(50) NOT NULL,
    transaction_type character varying(30) NOT NULL,
    supplier_id uuid,
    transaction_date timestamp with time zone NOT NULL,
    reference_no character varying(100),
    note text,
    status character varying(20) DEFAULT 'CONFIRMED'::character varying NOT NULL,
    created_by uuid NOT NULL,
    confirmed_by uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    tax_amount numeric(18,2) DEFAULT 0.00 NOT NULL,
    currency character varying(10) DEFAULT 'USD'::character varying NOT NULL,
    exchange_rate numeric(18,6) DEFAULT '1'::numeric NOT NULL,
    idempotency_key character varying(64),
    cancel_reason text,
    draft_paid_amount numeric(18,2) DEFAULT 0.00 NOT NULL,
    draft_payment_method character varying(30),
    cancelled_by uuid,
    cancelled_at timestamp with time zone,
    CONSTRAINT ck_stock_transactions_tax_nonnegative CHECK ((tax_amount >= (0)::numeric))
);


--
-- Name: supplier_debts; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.supplier_debts (
    id uuid NOT NULL,
    supplier_id uuid NOT NULL,
    stock_transaction_id uuid NOT NULL,
    document_no character varying(50) NOT NULL,
    original_amount numeric(18,2) NOT NULL,
    paid_amount numeric(18,2) DEFAULT '0'::numeric NOT NULL,
    remaining_amount numeric(18,2) NOT NULL,
    due_date date,
    status character varying(20) DEFAULT 'UNPAID'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    currency character varying(10) DEFAULT 'USD'::character varying NOT NULL,
    exchange_rate numeric(18,6) DEFAULT '1'::numeric NOT NULL,
    CONSTRAINT ck_supplier_debts_amounts_nonnegative CHECK (((original_amount >= (0)::numeric) AND (paid_amount >= (0)::numeric) AND (remaining_amount >= (0)::numeric)))
);


--
-- Name: suppliers; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.suppliers (
    id uuid NOT NULL,
    code character varying(50) NOT NULL,
    name character varying(200) NOT NULL,
    company_name character varying(200),
    phone character varying(50),
    address text,
    contact_person character varying(200),
    note text,
    status character varying(20) DEFAULT 'ACTIVE'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: system_settings; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.system_settings (
    id uuid NOT NULL,
    group_name character varying(50) NOT NULL,
    key character varying(100) NOT NULL,
    value jsonb NOT NULL,
    is_secret boolean DEFAULT false NOT NULL,
    updated_by uuid,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: units_of_measure; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.units_of_measure (
    id uuid NOT NULL,
    code character varying(50) NOT NULL,
    name character varying(200) NOT NULL,
    symbol character varying(20),
    category character varying(20) NOT NULL,
    base_uom_id uuid,
    conversion_factor numeric(30,12) DEFAULT '1'::numeric NOT NULL,
    decimal_precision integer DEFAULT 2 NOT NULL,
    description text,
    status character varying(20) DEFAULT 'ACTIVE'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_units_of_measure_factor_positive CHECK ((conversion_factor > (0)::numeric)),
    CONSTRAINT ck_uom_precision CHECK (((decimal_precision >= 0) AND (decimal_precision <= 8)))
);


--
-- Name: users; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.users (
    id uuid NOT NULL,
    full_name character varying(200) NOT NULL,
    email character varying(255) NOT NULL,
    password_hash character varying(255) NOT NULL,
    telegram_chat_id character varying(100),
    telegram_verified boolean DEFAULT false NOT NULL,
    role_id uuid NOT NULL,
    status character varying(20) DEFAULT 'ACTIVE'::character varying NOT NULL,
    token_version integer DEFAULT 0 NOT NULL,
    last_login_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    avatar text,
    telegram_name character varying(150)
);


--
-- Name: accounting_periods accounting_periods_end_date_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.accounting_periods
    ADD CONSTRAINT accounting_periods_end_date_key UNIQUE (end_date);


--
-- Name: accounting_periods accounting_periods_period_name_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.accounting_periods
    ADD CONSTRAINT accounting_periods_period_name_key UNIQUE (period_name);


--
-- Name: accounting_periods accounting_periods_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.accounting_periods
    ADD CONSTRAINT accounting_periods_pkey PRIMARY KEY (id);


--
-- Name: accounting_periods accounting_periods_start_date_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.accounting_periods
    ADD CONSTRAINT accounting_periods_start_date_key UNIQUE (start_date);


--
-- Name: alembic_version alembic_version_pkc; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.alembic_version
    ADD CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num);


--
-- Name: audit_logs audit_logs_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.audit_logs
    ADD CONSTRAINT audit_logs_pkey PRIMARY KEY (id);


--
-- Name: brands brands_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.brands
    ADD CONSTRAINT brands_pkey PRIMARY KEY (id);


--
-- Name: categories categories_code_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.categories
    ADD CONSTRAINT categories_code_key UNIQUE (code);


--
-- Name: categories categories_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.categories
    ADD CONSTRAINT categories_pkey PRIMARY KEY (id);


--
-- Name: customer_debts customer_debts_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_debts
    ADD CONSTRAINT customer_debts_pkey PRIMARY KEY (id);


--
-- Name: customers customers_code_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customers
    ADD CONSTRAINT customers_code_key UNIQUE (code);


--
-- Name: customers customers_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customers
    ADD CONSTRAINT customers_pkey PRIMARY KEY (id);


--
-- Name: document_sequences document_sequences_document_type_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.document_sequences
    ADD CONSTRAINT document_sequences_document_type_key UNIQUE (document_type);


--
-- Name: document_sequences document_sequences_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.document_sequences
    ADD CONSTRAINT document_sequences_pkey PRIMARY KEY (id);


--
-- Name: expenses expenses_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.expenses
    ADD CONSTRAINT expenses_pkey PRIMARY KEY (id);


--
-- Name: payments payments_payment_no_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.payments
    ADD CONSTRAINT payments_payment_no_key UNIQUE (payment_no);


--
-- Name: payments payments_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.payments
    ADD CONSTRAINT payments_pkey PRIMARY KEY (id);


--
-- Name: permissions permissions_code_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.permissions
    ADD CONSTRAINT permissions_code_key UNIQUE (code);


--
-- Name: permissions permissions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.permissions
    ADD CONSTRAINT permissions_pkey PRIMARY KEY (id);


--
-- Name: product_uom_prices product_uom_prices_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.product_uom_prices
    ADD CONSTRAINT product_uom_prices_pkey PRIMARY KEY (id);


--
-- Name: products products_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.products
    ADD CONSTRAINT products_pkey PRIMARY KEY (id);


--
-- Name: products products_sku_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.products
    ADD CONSTRAINT products_sku_key UNIQUE (sku);


--
-- Name: purchase_return_items purchase_return_items_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_return_items
    ADD CONSTRAINT purchase_return_items_pkey PRIMARY KEY (id);


--
-- Name: purchase_returns purchase_returns_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_returns
    ADD CONSTRAINT purchase_returns_pkey PRIMARY KEY (id);


--
-- Name: purchase_returns purchase_returns_return_no_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_returns
    ADD CONSTRAINT purchase_returns_return_no_key UNIQUE (return_no);


--
-- Name: role_permissions role_permissions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.role_permissions
    ADD CONSTRAINT role_permissions_pkey PRIMARY KEY (role_id, permission_id);


--
-- Name: roles roles_name_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.roles
    ADD CONSTRAINT roles_name_key UNIQUE (name);


--
-- Name: roles roles_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.roles
    ADD CONSTRAINT roles_pkey PRIMARY KEY (id);


--
-- Name: sale_items sale_items_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sale_items
    ADD CONSTRAINT sale_items_pkey PRIMARY KEY (id);


--
-- Name: sale_return_items sale_return_items_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sale_return_items
    ADD CONSTRAINT sale_return_items_pkey PRIMARY KEY (id);


--
-- Name: sale_returns sale_returns_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sale_returns
    ADD CONSTRAINT sale_returns_pkey PRIMARY KEY (id);


--
-- Name: sale_returns sale_returns_return_no_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sale_returns
    ADD CONSTRAINT sale_returns_return_no_key UNIQUE (return_no);


--
-- Name: sales sales_invoice_no_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales
    ADD CONSTRAINT sales_invoice_no_key UNIQUE (invoice_no);


--
-- Name: sales sales_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales
    ADD CONSTRAINT sales_pkey PRIMARY KEY (id);


--
-- Name: stock_balances stock_balances_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.stock_balances
    ADD CONSTRAINT stock_balances_pkey PRIMARY KEY (product_id);


--
-- Name: stock_movements stock_movements_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.stock_movements
    ADD CONSTRAINT stock_movements_pkey PRIMARY KEY (id);


--
-- Name: stock_transaction_items stock_transaction_items_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.stock_transaction_items
    ADD CONSTRAINT stock_transaction_items_pkey PRIMARY KEY (id);


--
-- Name: stock_transactions stock_transactions_document_no_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.stock_transactions
    ADD CONSTRAINT stock_transactions_document_no_key UNIQUE (document_no);


--
-- Name: stock_transactions stock_transactions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.stock_transactions
    ADD CONSTRAINT stock_transactions_pkey PRIMARY KEY (id);


--
-- Name: supplier_debts supplier_debts_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_debts
    ADD CONSTRAINT supplier_debts_pkey PRIMARY KEY (id);


--
-- Name: suppliers suppliers_code_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.suppliers
    ADD CONSTRAINT suppliers_code_key UNIQUE (code);


--
-- Name: suppliers suppliers_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.suppliers
    ADD CONSTRAINT suppliers_pkey PRIMARY KEY (id);


--
-- Name: system_settings system_settings_key_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.system_settings
    ADD CONSTRAINT system_settings_key_key UNIQUE (key);


--
-- Name: system_settings system_settings_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.system_settings
    ADD CONSTRAINT system_settings_pkey PRIMARY KEY (id);


--
-- Name: units_of_measure units_of_measure_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.units_of_measure
    ADD CONSTRAINT units_of_measure_pkey PRIMARY KEY (id);


--
-- Name: brands uq_brands_code; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.brands
    ADD CONSTRAINT uq_brands_code UNIQUE (code);


--
-- Name: product_uom_prices uq_product_uom_prices_product_uom; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.product_uom_prices
    ADD CONSTRAINT uq_product_uom_prices_product_uom UNIQUE (product_id, uom_id);


--
-- Name: sales uq_sales_idempotency_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales
    ADD CONSTRAINT uq_sales_idempotency_key UNIQUE (idempotency_key);


--
-- Name: stock_transactions uq_stock_transactions_idempotency_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.stock_transactions
    ADD CONSTRAINT uq_stock_transactions_idempotency_key UNIQUE (idempotency_key);


--
-- Name: units_of_measure uq_units_of_measure_code; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.units_of_measure
    ADD CONSTRAINT uq_units_of_measure_code UNIQUE (code);


--
-- Name: users users_email_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_email_key UNIQUE (email);


--
-- Name: users users_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_pkey PRIMARY KEY (id);


--
-- Name: ix_accounting_periods_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_accounting_periods_status ON public.accounting_periods USING btree (status);


--
-- Name: ix_audit_logs_created_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_audit_logs_created_at ON public.audit_logs USING btree (created_at);


--
-- Name: ix_audit_logs_user_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_audit_logs_user_id ON public.audit_logs USING btree (user_id);


--
-- Name: ix_customer_debts_customer_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_customer_debts_customer_id ON public.customer_debts USING btree (customer_id);


--
-- Name: ix_customer_debts_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_customer_debts_status ON public.customer_debts USING btree (status);


--
-- Name: ix_customers_name; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_customers_name ON public.customers USING btree (name);


--
-- Name: ix_customers_phone; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_customers_phone ON public.customers USING btree (phone);


--
-- Name: ix_expenses_created_by; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_expenses_created_by ON public.expenses USING btree (created_by);


--
-- Name: ix_expenses_expense_date; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_expenses_expense_date ON public.expenses USING btree (expense_date);


--
-- Name: ix_payments_created_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_payments_created_at ON public.payments USING btree (created_at);


--
-- Name: ix_payments_customer_debt_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_payments_customer_debt_id ON public.payments USING btree (customer_debt_id);


--
-- Name: ix_payments_reversal_of_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_payments_reversal_of_id ON public.payments USING btree (reversal_of_id);


--
-- Name: ix_payments_supplier_debt_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_payments_supplier_debt_id ON public.payments USING btree (supplier_debt_id);


--
-- Name: ix_product_uom_prices_product_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_product_uom_prices_product_id ON public.product_uom_prices USING btree (product_id);


--
-- Name: ix_products_base_uom_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_products_base_uom_id ON public.products USING btree (base_uom_id);


--
-- Name: ix_products_brand_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_products_brand_id ON public.products USING btree (brand_id);


--
-- Name: ix_products_category_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_products_category_id ON public.products USING btree (category_id);


--
-- Name: ix_products_name; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_products_name ON public.products USING btree (name);


--
-- Name: ix_products_purchase_uom_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_products_purchase_uom_id ON public.products USING btree (purchase_uom_id);


--
-- Name: ix_products_sale_uom_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_products_sale_uom_id ON public.products USING btree (sale_uom_id);


--
-- Name: ix_products_supplier_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_products_supplier_id ON public.products USING btree (supplier_id);


--
-- Name: ix_purchase_returns_stock_transaction_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_purchase_returns_stock_transaction_id ON public.purchase_returns USING btree (stock_transaction_id);


--
-- Name: ix_purchase_returns_supplier_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_purchase_returns_supplier_id ON public.purchase_returns USING btree (supplier_id);


--
-- Name: ix_sales_customer_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sales_customer_id ON public.sales USING btree (customer_id);


--
-- Name: ix_sales_sale_date; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_sales_sale_date ON public.sales USING btree (sale_date);


--
-- Name: ix_stock_movements_created_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_stock_movements_created_at ON public.stock_movements USING btree (created_at);


--
-- Name: ix_stock_movements_product_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_stock_movements_product_id ON public.stock_movements USING btree (product_id);


--
-- Name: ix_stock_transactions_created_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_stock_transactions_created_at ON public.stock_transactions USING btree (transaction_date);


--
-- Name: ix_stock_transactions_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_stock_transactions_status ON public.stock_transactions USING btree (status);


--
-- Name: ix_supplier_debts_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_supplier_debts_status ON public.supplier_debts USING btree (status);


--
-- Name: ix_supplier_debts_supplier_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_supplier_debts_supplier_id ON public.supplier_debts USING btree (supplier_id);


--
-- Name: ix_suppliers_name; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_suppliers_name ON public.suppliers USING btree (name);


--
-- Name: ix_units_of_measure_base_uom_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_units_of_measure_base_uom_id ON public.units_of_measure USING btree (base_uom_id);


--
-- Name: ix_units_of_measure_category; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_units_of_measure_category ON public.units_of_measure USING btree (category);


--
-- Name: ix_users_role_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_users_role_id ON public.users USING btree (role_id);


--
-- Name: accounting_periods accounting_periods_closed_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.accounting_periods
    ADD CONSTRAINT accounting_periods_closed_by_fkey FOREIGN KEY (closed_by) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: accounting_periods accounting_periods_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.accounting_periods
    ADD CONSTRAINT accounting_periods_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: audit_logs audit_logs_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.audit_logs
    ADD CONSTRAINT audit_logs_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: customer_debts customer_debts_customer_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_debts
    ADD CONSTRAINT customer_debts_customer_id_fkey FOREIGN KEY (customer_id) REFERENCES public.customers(id) ON DELETE RESTRICT;


--
-- Name: customer_debts customer_debts_sale_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.customer_debts
    ADD CONSTRAINT customer_debts_sale_id_fkey FOREIGN KEY (sale_id) REFERENCES public.sales(id) ON DELETE RESTRICT;


--
-- Name: expenses expenses_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.expenses
    ADD CONSTRAINT expenses_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: payments fk_payments_customer_debt_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.payments
    ADD CONSTRAINT fk_payments_customer_debt_id FOREIGN KEY (customer_debt_id) REFERENCES public.customer_debts(id) ON DELETE SET NULL;


--
-- Name: payments fk_payments_supplier_debt_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.payments
    ADD CONSTRAINT fk_payments_supplier_debt_id FOREIGN KEY (supplier_debt_id) REFERENCES public.supplier_debts(id) ON DELETE SET NULL;


--
-- Name: products fk_products_base_uom_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.products
    ADD CONSTRAINT fk_products_base_uom_id FOREIGN KEY (base_uom_id) REFERENCES public.units_of_measure(id) ON DELETE RESTRICT;


--
-- Name: products fk_products_purchase_uom_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.products
    ADD CONSTRAINT fk_products_purchase_uom_id FOREIGN KEY (purchase_uom_id) REFERENCES public.units_of_measure(id) ON DELETE RESTRICT;


--
-- Name: products fk_products_sale_uom_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.products
    ADD CONSTRAINT fk_products_sale_uom_id FOREIGN KEY (sale_uom_id) REFERENCES public.units_of_measure(id) ON DELETE RESTRICT;


--
-- Name: products fk_products_supplier_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.products
    ADD CONSTRAINT fk_products_supplier_id FOREIGN KEY (supplier_id) REFERENCES public.suppliers(id) ON DELETE SET NULL;


--
-- Name: payments payments_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.payments
    ADD CONSTRAINT payments_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: payments payments_customer_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.payments
    ADD CONSTRAINT payments_customer_id_fkey FOREIGN KEY (customer_id) REFERENCES public.customers(id) ON DELETE SET NULL;


--
-- Name: payments payments_reversal_of_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.payments
    ADD CONSTRAINT payments_reversal_of_id_fkey FOREIGN KEY (reversal_of_id) REFERENCES public.payments(id) ON DELETE SET NULL;


--
-- Name: payments payments_reversed_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.payments
    ADD CONSTRAINT payments_reversed_by_fkey FOREIGN KEY (reversed_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: payments payments_sale_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.payments
    ADD CONSTRAINT payments_sale_id_fkey FOREIGN KEY (sale_id) REFERENCES public.sales(id) ON DELETE SET NULL;


--
-- Name: payments payments_supplier_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.payments
    ADD CONSTRAINT payments_supplier_id_fkey FOREIGN KEY (supplier_id) REFERENCES public.suppliers(id) ON DELETE SET NULL;


--
-- Name: product_uom_prices product_uom_prices_product_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.product_uom_prices
    ADD CONSTRAINT product_uom_prices_product_id_fkey FOREIGN KEY (product_id) REFERENCES public.products(id) ON DELETE CASCADE;


--
-- Name: product_uom_prices product_uom_prices_uom_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.product_uom_prices
    ADD CONSTRAINT product_uom_prices_uom_id_fkey FOREIGN KEY (uom_id) REFERENCES public.units_of_measure(id) ON DELETE RESTRICT;


--
-- Name: products products_brand_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.products
    ADD CONSTRAINT products_brand_id_fkey FOREIGN KEY (brand_id) REFERENCES public.brands(id) ON DELETE SET NULL;


--
-- Name: products products_category_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.products
    ADD CONSTRAINT products_category_id_fkey FOREIGN KEY (category_id) REFERENCES public.categories(id) ON DELETE SET NULL;


--
-- Name: purchase_return_items purchase_return_items_product_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_return_items
    ADD CONSTRAINT purchase_return_items_product_id_fkey FOREIGN KEY (product_id) REFERENCES public.products(id) ON DELETE RESTRICT;


--
-- Name: purchase_return_items purchase_return_items_purchase_return_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_return_items
    ADD CONSTRAINT purchase_return_items_purchase_return_id_fkey FOREIGN KEY (purchase_return_id) REFERENCES public.purchase_returns(id) ON DELETE CASCADE;


--
-- Name: purchase_return_items purchase_return_items_stock_transaction_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_return_items
    ADD CONSTRAINT purchase_return_items_stock_transaction_item_id_fkey FOREIGN KEY (stock_transaction_item_id) REFERENCES public.stock_transaction_items(id) ON DELETE RESTRICT;


--
-- Name: purchase_returns purchase_returns_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_returns
    ADD CONSTRAINT purchase_returns_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: purchase_returns purchase_returns_stock_transaction_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_returns
    ADD CONSTRAINT purchase_returns_stock_transaction_id_fkey FOREIGN KEY (stock_transaction_id) REFERENCES public.stock_transactions(id) ON DELETE RESTRICT;


--
-- Name: purchase_returns purchase_returns_supplier_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.purchase_returns
    ADD CONSTRAINT purchase_returns_supplier_id_fkey FOREIGN KEY (supplier_id) REFERENCES public.suppliers(id) ON DELETE SET NULL;


--
-- Name: role_permissions role_permissions_permission_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.role_permissions
    ADD CONSTRAINT role_permissions_permission_id_fkey FOREIGN KEY (permission_id) REFERENCES public.permissions(id) ON DELETE CASCADE;


--
-- Name: role_permissions role_permissions_role_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.role_permissions
    ADD CONSTRAINT role_permissions_role_id_fkey FOREIGN KEY (role_id) REFERENCES public.roles(id) ON DELETE CASCADE;


--
-- Name: sale_items sale_items_product_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sale_items
    ADD CONSTRAINT sale_items_product_id_fkey FOREIGN KEY (product_id) REFERENCES public.products(id) ON DELETE RESTRICT;


--
-- Name: sale_items sale_items_sale_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sale_items
    ADD CONSTRAINT sale_items_sale_id_fkey FOREIGN KEY (sale_id) REFERENCES public.sales(id) ON DELETE CASCADE;


--
-- Name: sale_return_items sale_return_items_product_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sale_return_items
    ADD CONSTRAINT sale_return_items_product_id_fkey FOREIGN KEY (product_id) REFERENCES public.products(id) ON DELETE RESTRICT;


--
-- Name: sale_return_items sale_return_items_sale_item_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sale_return_items
    ADD CONSTRAINT sale_return_items_sale_item_id_fkey FOREIGN KEY (sale_item_id) REFERENCES public.sale_items(id) ON DELETE RESTRICT;


--
-- Name: sale_return_items sale_return_items_sale_return_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sale_return_items
    ADD CONSTRAINT sale_return_items_sale_return_id_fkey FOREIGN KEY (sale_return_id) REFERENCES public.sale_returns(id) ON DELETE CASCADE;


--
-- Name: sale_returns sale_returns_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sale_returns
    ADD CONSTRAINT sale_returns_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: sale_returns sale_returns_sale_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sale_returns
    ADD CONSTRAINT sale_returns_sale_id_fkey FOREIGN KEY (sale_id) REFERENCES public.sales(id) ON DELETE RESTRICT;


--
-- Name: sales sales_cashier_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales
    ADD CONSTRAINT sales_cashier_id_fkey FOREIGN KEY (cashier_id) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: sales sales_customer_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sales
    ADD CONSTRAINT sales_customer_id_fkey FOREIGN KEY (customer_id) REFERENCES public.customers(id) ON DELETE RESTRICT;


--
-- Name: stock_balances stock_balances_product_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.stock_balances
    ADD CONSTRAINT stock_balances_product_id_fkey FOREIGN KEY (product_id) REFERENCES public.products(id) ON DELETE CASCADE;


--
-- Name: stock_movements stock_movements_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.stock_movements
    ADD CONSTRAINT stock_movements_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: stock_movements stock_movements_product_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.stock_movements
    ADD CONSTRAINT stock_movements_product_id_fkey FOREIGN KEY (product_id) REFERENCES public.products(id) ON DELETE RESTRICT;


--
-- Name: stock_transaction_items stock_transaction_items_product_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.stock_transaction_items
    ADD CONSTRAINT stock_transaction_items_product_id_fkey FOREIGN KEY (product_id) REFERENCES public.products(id) ON DELETE RESTRICT;


--
-- Name: stock_transaction_items stock_transaction_items_stock_transaction_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.stock_transaction_items
    ADD CONSTRAINT stock_transaction_items_stock_transaction_id_fkey FOREIGN KEY (stock_transaction_id) REFERENCES public.stock_transactions(id) ON DELETE CASCADE;


--
-- Name: stock_transactions stock_transactions_cancelled_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.stock_transactions
    ADD CONSTRAINT stock_transactions_cancelled_by_fkey FOREIGN KEY (cancelled_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: stock_transactions stock_transactions_confirmed_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.stock_transactions
    ADD CONSTRAINT stock_transactions_confirmed_by_fkey FOREIGN KEY (confirmed_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: stock_transactions stock_transactions_created_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.stock_transactions
    ADD CONSTRAINT stock_transactions_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id) ON DELETE RESTRICT;


--
-- Name: stock_transactions stock_transactions_supplier_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.stock_transactions
    ADD CONSTRAINT stock_transactions_supplier_id_fkey FOREIGN KEY (supplier_id) REFERENCES public.suppliers(id) ON DELETE SET NULL;


--
-- Name: supplier_debts supplier_debts_stock_transaction_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_debts
    ADD CONSTRAINT supplier_debts_stock_transaction_id_fkey FOREIGN KEY (stock_transaction_id) REFERENCES public.stock_transactions(id) ON DELETE RESTRICT;


--
-- Name: supplier_debts supplier_debts_supplier_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.supplier_debts
    ADD CONSTRAINT supplier_debts_supplier_id_fkey FOREIGN KEY (supplier_id) REFERENCES public.suppliers(id) ON DELETE RESTRICT;


--
-- Name: system_settings system_settings_updated_by_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.system_settings
    ADD CONSTRAINT system_settings_updated_by_fkey FOREIGN KEY (updated_by) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: units_of_measure units_of_measure_base_uom_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.units_of_measure
    ADD CONSTRAINT units_of_measure_base_uom_id_fkey FOREIGN KEY (base_uom_id) REFERENCES public.units_of_measure(id) ON DELETE RESTRICT;


--
-- Name: users users_role_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_role_id_fkey FOREIGN KEY (role_id) REFERENCES public.roles(id) ON DELETE RESTRICT;


--
-- PostgreSQL database dump complete
--

\unrestrict LeRavaxVudIkOfk2P3C5kyztNWyUSn2s1n1MEuBbvC5jK2ajGf99IlpRQQ64yJI

