import { patch } from "@web/core/utils/patch";
import { ListRenderer } from "@web/views/list/list_renderer";

const details = new Map([
    ["account.move", new Set(["account.move.line"])],
    ["account.payment.term", new Set(["account.payment.term.line"])],
]);
const lineNumberColumn = {
    id: "account_enhancement_line_number",
    type: "account_enhancement_line_number",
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
