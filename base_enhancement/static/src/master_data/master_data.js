import { patch } from "@web/core/utils/patch";
import { FormController } from "@web/views/form/form_controller";
import { ListController } from "@web/views/list/list_controller";
import { ListRenderer } from "@web/views/list/list_renderer";

/**
 * Screens opened with `master_data_readonly` in their context are for consultation only.
 * The standard create/edit/delete context keys do the main part; archiving, reordering
 * rows and the header and row buttons do not look at them. Access rights stay the real protection.
 */
patch(ListController.prototype, {
    setup() {
        super.setup();
        if (this.props.context.master_data_readonly) {
            this.archiveEnabled = false;
            this.archInfo = {
                ...this.archInfo,
                headerButtons: [],
                columns: this.archInfo.columns.filter((column) => column.type !== "button_group"),
            };
        }
    },
});

// Also covers the lists inside forms: the context is the one of the whole screen.
patch(ListRenderer.prototype, {
    get canResequenceRows() {
        return (
            !this.props.list.model.config.context?.master_data_readonly && super.canResequenceRows
        );
    },
});

patch(FormController.prototype, {
    get archiveEnabled() {
        return !this.props.context.master_data_readonly && super.archiveEnabled;
    },
    get className() {
        const result = super.className;
        if (this.props.context.master_data_readonly) {
            result.o_master_data_readonly = true;
        }
        return result;
    },
});
