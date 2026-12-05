import { inputFiles } from "@web/../tests/utils";
import { registry } from "@web/core/registry";

// A balanced trial balance. "Cpte" is not a known header for the account
// code, so the required target starts unmapped; the cash account (571000) has
// a credit balance, which the controls report as finding A-X1.
const TRIAL_BALANCE = [
    "Cpte;Intitulé;Solde initial débit;Solde initial crédit;Mouvement débit;" +
        "Mouvement crédit;Solde débit;Solde crédit",
    "101000;Capital;0;5000000;0;0;0;5000000",
    "521000;Banque;5000000;0;3000000;1000000;7000000;0",
    "571000;Caisse;0;0;0;200000;0;200000",
    "601000;Achats;0;0;1000000;0;1000000;0",
    "701000;Ventes;0;0;0;2800000;0;2800000",
].join("\n");

const accountCard = ".modal .o_vf_mapping_card[data-header='Cpte']";

/**
 * Upload -> mapping -> run controls -> findings, as a restricted auditor.
 * Started on the audit cases by tests/test_tour.py, which creates the case.
 */
registry.category("web_tour.tours").add("verifiscale_audit_flow", {
    steps: () => [
        {
            content: "Open the case of the taxpayer",
            trigger: ".o_kanban_record:contains(SOCIETE ALPHA SARL)",
            run: "click",
        },
        {
            content: "Go to the data of the case",
            trigger: ".o_form_view .o_notebook .nav-link[name=data]",
            run: "click",
        },
        {
            content: "Start the import wizard",
            trigger: ".o_form_view button[name=action_import_file]",
            run: "click",
        },
        {
            content: "The wizard proposes a trial balance for the case's fiscal year",
            trigger: ".modal .o_field_widget[name=kind] :is(select, input)",
        },
        {
            content: "Upload the trial balance",
            trigger: ".modal .o_field_widget[name=file]",
            async run() {
                const file = new File([TRIAL_BALANCE], "balance.csv", { type: "text/csv" });
                await inputFiles(".modal .o_field_widget[name=file] input[type=file]", [file]);
            },
        },
        {
            content: "The file is attached",
            trigger: ".modal .o_field_widget[name=file] input[type=text]:value(balance.csv)",
        },
        {
            content: "Read the file",
            trigger: ".modal button[name=action_read_file]",
            run: "click",
        },
        {
            content: "The grid shows one card per column, with the header and sample values",
            trigger: `${accountCard} .o_vf_mapping_samples li:contains(101000)`,
        },
        {
            content: "The known headers are mapped already",
            trigger:
                ".modal .o_vf_mapping_card[data-header='Solde débit'][data-target=closing_debit]",
        },
        {
            content: "The account code is required and not mapped yet",
            trigger: ".modal .o_vf_mapping_missing[data-target=account_code]",
        },
        {
            content: "The server check says the same",
            trigger: ".modal .alert-danger:contains(Required columns not mapped)",
        },
        {
            content: "A target used by another column cannot be picked twice",
            trigger: `${accountCard} select`,
            run() {
                const option = this.anchor.querySelector("option[value=closing_debit]");
                if (!option || !option.disabled) {
                    throw new Error("A target already mapped must be disabled elsewhere");
                }
            },
        },
        {
            content: "Map the column to the account code",
            trigger: `${accountCard} select`,
            run: "select account_code",
        },
        {
            content: "Every required target is now mapped",
            trigger: ".modal .o_vf_mapping_complete",
        },
        {
            content: "The outdated problem is no longer shown",
            trigger: ".modal:not(:has(.alert-danger))",
        },
        {
            content: "The card shows the new target",
            trigger: `${accountCard}[data-target=account_code] .badge:contains(Required)`,
        },
        {
            content: "Confirm the import",
            trigger: ".modal button[name=action_confirm]",
            run: "click",
        },
        {
            content: "The dataset is imported with its five rows",
            trigger: ".o_form_view .o_field_widget[name=line_count]:contains(5)",
        },
        {
            content: "Back to the case",
            trigger: ".o_control_panel .o_back_button",
            run: "click",
        },
        {
            content: "Go to the controls of the case",
            trigger: ".o_form_view .o_notebook .nav-link[name=controls]",
            run: "click",
        },
        {
            content: "Open the run wizard",
            trigger: ".o_form_view button[name=action_run_controls]",
            run: "click",
        },
        {
            content: "The wizard lists the imported trial balance",
            trigger: ".modal .o_field_widget[name=dataset_summary]:contains(5 rows)",
        },
        {
            content: "Run the controls",
            trigger: ".modal button[name=action_run]",
            run: "click",
        },
        {
            content: "The findings are listed by severity: open the serious ones",
            trigger: ".o_list_view .o_group_header:contains(High)",
            run: "click",
        },
        {
            content: "Open the cash finding",
            trigger: ".o_list_view .o_data_row:contains(A-X1) .o_data_cell[name=name]",
            run: "click",
        },
        {
            content: "The finding shows its control code",
            trigger: ".o_form_view .o_field_widget[name=code]:contains(A-X1)",
        },
    ],
});
