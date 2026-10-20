import projects.seller_workspace.scripts.maintenance.billing_dispatch as MBD


def test_billing_dispatch_rejects_retired_sheet_workflow():
    assert MBD.main([]) == 2


def test_billing_entrypoint_has_no_sheet_dispatch_import():
    assert "dispatch_billing" not in vars(MBD)
