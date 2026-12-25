import { patch } from "@web/core/utils/patch";
import { ListRenderer } from "@web/views/list/list_renderer";

const details = new Map([
    ["product.product", new Set(["product.supplierinfo", "product.packaging"])],
    ["product.template", new Set(["product.supplierinfo", "product.packaging", "product.template.attribute.line"])],
]);
const lineNumberColumn = {
    id: "product_enhancement_line_number",
    type: "product_enhancement_line_number",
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
