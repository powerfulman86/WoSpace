import { patch } from "@web/core/utils/patch";
import { ListRenderer } from "@web/views/list/list_renderer";

const details = new Map([
    ["stock.picking", new Set(["stock.move", "stock.move.line", "stock.package_level"])],
    ["stock.move", new Set(["stock.move.line"])],
    ["stock.return.picking", new Set(["stock.return.picking.line"])],
    ["stock.picking.batch", new Set(["stock.picking", "stock.move", "stock.move.line"])],
    ["stock.landed.cost", new Set(["stock.landed.cost.lines", "stock.valuation.adjustment.lines"])],
]);
const lineNumberColumn = {
    id: "stock_enhancement_line_number",
    type: "stock_enhancement_line_number",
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
