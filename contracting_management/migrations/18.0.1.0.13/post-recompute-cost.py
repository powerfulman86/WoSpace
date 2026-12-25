from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {"active_test": False})
    contracts = env["contracting.order"]
    estimate_fields = (
        "labour_estimate_cost",
        "material_estimate_cost",
        "subcontract_estimate_cost",
        "overhead_estimate_cost",
    )
    last_id = 0
    while batch := contracts.search([("id", ">", last_id)], order="id", limit=1000):
        for field_name in estimate_fields:
            env.add_to_compute(contracts._fields[field_name], batch)
        batch.modified(estimate_fields)
        env.flush_all()
        last_id = batch[-1].id
        env.invalidate_all(flush=False)
