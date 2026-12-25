import { patch } from "@web/core/utils/patch";
import { ListRenderer } from "@web/views/list/list_renderer";

const details = new Map([
    ["contracting.order", new Set(["contracting.order.line", "account.analytic.line"])],
    ["contracting.order.template", new Set(["contracting.order.template.line"])],
    ["contracting.order.sub", new Set(["contracting.order.sub.task", "contracting.order.line"])],
    ["contracting.variation.order", new Set(["contracting.variation.line"])],
    ["contracting.clearance", new Set(["contracting.clearance.line"])],
    ["contracting.order.sub.task", new Set(["purchase.order.line"])],
]);
const lineNumberColumn = {
    id: "contracting_management_line_number",
    type: "contracting_management_line_number",
    attrs: { width: "36px" },
};

patch(ListRenderer.prototype, {
    getActiveColumns(list) {
        const columns = super.getActiveColumns(list);
        if (this.isX2Many && !list.isGrouped && details.get(list._parent?.resModel)?.has(list.resModel)) {
            return [lineNumberColumn, ...columns];
        }
        return columns;
    },
});
