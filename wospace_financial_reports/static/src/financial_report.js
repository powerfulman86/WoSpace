import { Component, onWillStart, useState } from "@odoo/owl";
import { download } from "@web/core/network/download";
import { DateTimeInput } from "@web/core/datetime/datetime_input";
import { deserializeDate, formatDate, serializeDate } from "@web/core/l10n/dates";
import { Dropdown } from "@web/core/dropdown/dropdown";
import { DropdownItem } from "@web/core/dropdown/dropdown_item";
import { formatFloat } from "@web/core/utils/numbers";
import { formatMonetary } from "@web/views/fields/formatters";
import { KeepLast } from "@web/core/utils/concurrency";
import { Layout } from "@web/search/layout";
import { MultiRecordSelector } from "@web/core/record_selectors/multi_record_selector";
import { registry } from "@web/core/registry";
import { _t } from "@web/core/l10n/translation";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";
import { user } from "@web/core/user";
import { useService } from "@web/core/utils/hooks";
import { useSetupAction } from "@web/search/action_hook";

const MODEL = "wospace.financial.report";

export class FinancialReport extends Component {
    static template = "wospace_financial_reports.FinancialReport";
    static components = { DateTimeInput, Dropdown, DropdownItem, Layout, MultiRecordSelector };
    static props = { ...standardActionServiceProps };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.ui = useService("ui");
        this.keepLast = new KeepLast();
        this.code = this.props.action.params.report;
        const saved = this.props.state?.financialReport;
        this.state = useState({
            report: null,
            options: saved?.options || {},
            unfolded: saved?.unfolded || {},
            children: {},
            search: saved?.search || "",
            loading: false,
        });
        useSetupAction({
            getLocalState: () => ({
                financialReport: {
                    options: { ...this.state.options },
                    unfolded: { ...this.state.unfolded },
                    search: this.state.search,
                },
            }),
        });
        this.presets = [
            ["today", _t("Today")],
            ["this_month", _t("This Month")],
            ["this_quarter", _t("This Quarter")],
            ["this_year", _t("This Fiscal Year")],
            ["last_month", _t("Last Month")],
            ["last_quarter", _t("Last Quarter")],
            ["last_year", _t("Last Fiscal Year")],
        ];
        this.comparisons = [
            ["none", _t("No Comparison")],
            ["previous", _t("Previous Period")],
            ["last_year", _t("Same Period Last Year")],
        ];
        this.accountKinds = [
            ["both", _t("Receivable and Payable")],
            ["receivable", _t("Receivable")],
            ["payable", _t("Payable")],
        ];
        this.agingBases = [
            ["due", _t("Based on Due Date")],
            ["invoice", _t("Based on Invoice Date")],
        ];
        onWillStart(() => this.load());
    }

    // Loading ---------------------------------------------------------------

    async load(changes = {}) {
        const options = { ...this.state.options, ...changes };
        this.state.loading = true;
        try {
            const report = await this.keepLast.add(
                this.orm.call(MODEL, "get_report", [this.code, options])
            );
            for (const line of report.lines) {
                // Sections start open; what the user folded stays folded.
                if (["section", "subtotal"].includes(line.kind) && !(line.id in this.state.unfolded)) {
                    this.state.unfolded[line.id] = true;
                }
            }
            const lazyIds = report.lines
                .filter((line) => line.lazy && this.state.unfolded[line.id])
                .map((line) => line.id);
            this.state.children = {};
            this.state.report = report;
            this.state.options = report.options;
            await Promise.all(lazyIds.map((id) => this.loadChildren(id)));
        } finally {
            this.state.loading = false;
        }
    }

    async loadChildren(lineId) {
        const known = this.state.children[lineId];
        const options = this.state.options;
        const page = await this.orm.call(MODEL, "get_children", [
            this.code,
            options,
            lineId,
            known?.offset || 0,
        ]);
        if (options !== this.state.options) {
            return; // the filters changed while loading
        }
        this.state.children[lineId] = {
            lines: [...(known?.lines || []), ...page.lines],
            offset: page.offset,
            more: page.more,
        };
    }

    // Lines -----------------------------------------------------------------

    get unfoldedIds() {
        return Object.keys(this.state.unfolded).filter((id) => this.state.unfolded[id]);
    }

    get visibleLines() {
        const { report, unfolded, children } = this.state;
        const term = this.state.search.trim().toLowerCase();
        const matching = term && this.matchingIds(report.lines, term);
        const open = new Set();
        const result = [];
        for (const line of report.lines) {
            if (matching ? !matching.has(line.id) : line.parent && !open.has(line.parent)) {
                continue;
            }
            result.push(line);
            if (line.has_children && unfolded[line.id]) {
                open.add(line.id);
                if (children[line.id]) {
                    result.push(...children[line.id].lines);
                    if (children[line.id].more) {
                        result.push({ id: `${line.id}/more`, more: line.id, cells: [] });
                    }
                }
            }
        }
        return result;
    }

    /** Lines matching the search, together with the sections they belong to. */
    matchingIds(lines, term) {
        const byId = Object.fromEntries(lines.map((line) => [line.id, line]));
        const ids = new Set();
        for (const line of lines) {
            if (line.kind !== "total" && line.name.toLowerCase().includes(term)) {
                for (let current = line; current; current = byId[current.parent]) {
                    ids.add(current.id);
                }
            }
        }
        return ids;
    }

    get foldableLines() {
        return this.state.report.lines.filter((line) => line.has_children);
    }

    get allUnfolded() {
        const lines = this.foldableLines;
        return lines.length > 0 && lines.every((line) => this.state.unfolded[line.id]);
    }

    async toggle(line) {
        if (!line.has_children) {
            return;
        }
        this.state.unfolded[line.id] = !this.state.unfolded[line.id];
        if (line.lazy && this.state.unfolded[line.id] && !this.state.children[line.id]) {
            await this.loadChildren(line.id);
        }
    }

    async toggleAll() {
        const unfold = !this.allUnfolded;
        const missing = [];
        for (const line of this.foldableLines) {
            this.state.unfolded[line.id] = unfold;
            if (unfold && line.lazy && !this.state.children[line.id]) {
                missing.push(line.id);
            }
        }
        this.state.loading = true;
        try {
            // A few at a time, to keep the server responsive.
            while (missing.length) {
                await Promise.all(missing.splice(0, 5).map((id) => this.loadChildren(id)));
            }
        } finally {
            this.state.loading = false;
        }
    }

    async open(line, column) {
        if (!line.can_open) {
            return;
        }
        const period = this.state.report.columns[column]?.period || 0;
        const action = await this.orm.call(MODEL, "open_line", [
            this.code,
            this.state.options,
            line.id,
            period,
        ]);
        this.action.doAction(action);
    }

    // Formatting ------------------------------------------------------------

    format(cell) {
        const { value, type } = cell;
        if (value === null || value === false || value === "") {
            return "";
        }
        switch (type) {
            case "monetary":
                return formatMonetary(value || 0, {
                    currencyId: this.state.report.currency_id,
                    noSymbol: true,
                });
            case "percent":
                return `${formatFloat(value, { digits: [16, 1] })}%`;
            case "number":
                return formatFloat(value, { digits: [16, 2] });
            case "date":
                return formatDate(deserializeDate(value));
        }
        return value;
    }

    isNumeric(type) {
        return !["text", "date"].includes(type);
    }

    cellClass(cell, line) {
        return {
            "text-end text-nowrap o_wfr_number": this.isNumeric(cell.type),
            "text-danger": this.isNumeric(cell.type) && cell.value < 0,
            "text-muted": cell.type === "monetary" && !cell.value,
            "text-nowrap": cell.type === "date",
            o_wfr_clickable: line.can_open && this.isNumeric(cell.type) && cell.value !== null,
        };
    }

    // Filters ---------------------------------------------------------------

    label(choices, value) {
        return choices.find(([key]) => key === value)?.[1] || "";
    }

    get dateLabel() {
        return this.label(this.presets, this.state.options.preset) || this.state.report.subtitle;
    }

    get compareLabel() {
        const { compare, compare_count: count } = this.state.options;
        const label = this.label(this.comparisons, compare);
        return compare === "none" || count === 1 ? label : `${label} × ${count}`;
    }

    date(key) {
        const value = this.state.options[key];
        return value ? deserializeDate(value) : false;
    }

    setDate(key, value) {
        if (!value) {
            return;
        }
        const changes = { preset: "custom", [key]: serializeDate(value) };
        const { date_from: from, date_to: to } = { ...this.state.options, ...changes };
        if (!this.state.report.features.as_of && from > to) {
            changes[key === "date_from" ? "date_to" : "date_from"] = changes[key];
        }
        return this.load(changes);
    }

    setNumber(key, ev) {
        const value = parseInt(ev.target.value, 10);
        if (value > 0) {
            this.load({ [key]: value });
        }
    }

    get activeFilterCount() {
        const { journal_ids: journals, partner_ids: partners, analytic_ids: analytic } = this.state.options;
        return journals.length + partners.length + analytic.length;
    }

    // Export ----------------------------------------------------------------

    async export(format) {
        this.ui.block();
        try {
            await download({
                url: "/wospace_financial_reports/export",
                data: {
                    report: this.code,
                    options: JSON.stringify(this.state.options),
                    company_ids: JSON.stringify(user.context.allowed_company_ids),
                    unfolded: JSON.stringify(this.unfoldedIds),
                    file_format: format,
                },
            });
        } finally {
            this.ui.unblock();
        }
    }
}

registry.category("actions").add("wospace_financial_report", FinancialReport);
