import { Component, onWillStart, onWillUpdateProps } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

// The server joins the sample values of a column with this separator.
const SAMPLE_SEPARATOR = " | ";
const MAX_SAMPLES = 3;

/**
 * Column-mapping grid for the import wizard: one card per column of the
 * uploaded file (header, sample values, target dropdown).
 *
 * It is an editor over a one2many whose lines hold a header, a sample text and
 * a selection of target fields. The server stays the source of truth: the
 * labels come from the selection field, and the targets valid for the file
 * kind and the required targets still missing come from a JSON field on the
 * parent record (``{targets: [{key, required}], missing: [key]}``), so a new
 * file kind needs no change here.
 */
export class MappingGridField extends Component {
    static template = "verifiscale.MappingGridField";
    static props = {
        ...standardFieldProps,
        headerField: { type: String, optional: true },
        sampleField: { type: String, optional: true },
        targetField: { type: String, optional: true },
        specField: { type: String, optional: true },
    };
    static defaultProps = {
        headerField: "header",
        sampleField: "sample",
        targetField: "field",
        specField: "mapping_spec",
    };

    setup() {
        onWillStart(() => this.loadAllColumns(this.props));
        onWillUpdateProps((nextProps) => this.loadAllColumns(nextProps));
    }

    /**
     * A one2many shows a page of lines at a time; every column of the file
     * must be visible here, so load them all.
     */
    async loadAllColumns(props) {
        const list = props.record.data[props.name];
        if (list.count > list.records.length) {
            await list.load({ limit: list.count, offset: 0 });
        }
    }

    get list() {
        return this.props.record.data[this.props.name];
    }

    get spec() {
        return this.props.record.data[this.props.specField] || {};
    }

    /** Translated label of every target, from the selection field. */
    get labels() {
        const field = this.list.fields[this.props.targetField];
        return new Map(field.selection || []);
    }

    /** Targets valid for this file, in the order given by the server. */
    get targets() {
        const labels = this.labels;
        const targets = this.spec.targets || [...labels.keys()].map((key) => ({ key }));
        return targets
            .filter((target) => labels.has(target.key))
            .map((target) => ({
                key: target.key,
                label: labels.get(target.key),
                required: Boolean(target.required),
            }));
    }

    /** Target -> the columns mapped to it (more than one is a duplicate). */
    get usage() {
        const usage = new Map();
        for (const record of this.list.records) {
            const value = record.data[this.props.targetField];
            if (value) {
                usage.set(value, [...(usage.get(value) || []), record]);
            }
        }
        return usage;
    }

    /** Required targets not mapped yet: the server's answer, kept in step locally. */
    get missingTargets() {
        const usage = this.usage;
        const missing = new Set((this.spec.missing || []).filter((key) => !usage.has(key)));
        for (const target of this.targets) {
            if (target.required && !usage.has(target.key)) {
                missing.add(target.key);
            }
        }
        const labels = this.labels;
        return [...missing].map((key) => ({ key, label: labels.get(key) || key }));
    }

    /** Targets fed by more than one column (the grid does not let new ones in). */
    get duplicateTargets() {
        const labels = this.labels;
        return [...this.usage]
            .filter(([, records]) => records.length > 1)
            .map(([key]) => ({ key, label: labels.get(key) || key }));
    }

    get isComplete() {
        return (
            this.targets.some((target) => target.required) &&
            !this.missingTargets.length &&
            !this.duplicateTargets.length
        );
    }

    get mappedCount() {
        return this.list.records.filter((record) => record.data[this.props.targetField]).length;
    }

    get summary() {
        return _t("%(mapped)s of %(total)s columns mapped", {
            mapped: this.mappedCount,
            total: this.list.records.length,
        });
    }

    get columns() {
        const { headerField, sampleField, targetField } = this.props;
        const targets = this.targets;
        const usage = this.usage;
        const labels = this.labels;
        return this.list.records.map((record, index) => {
            const value = record.data[targetField] || "";
            const target = targets.find((item) => item.key === value);
            const options = targets.map((item) => {
                const others = (usage.get(item.key) || []).filter((other) => other !== record);
                const taken = others.length > 0 && item.key !== value;
                let label = item.required
                    ? _t("%(target)s (required)", { target: item.label })
                    : item.label;
                if (taken) {
                    label = _t("%(target)s - used by %(column)s", {
                        target: label,
                        column: others[0].data[headerField] || "",
                    });
                }
                return { value: item.key, label, disabled: taken };
            });
            const unknown = Boolean(value) && !target;
            if (unknown) {
                // Kept visible so the auditor can see and change it.
                options.unshift({ value, label: labels.get(value) || value, disabled: false });
            }
            return {
                id: record.id,
                record,
                position: index + 1,
                inputId: `${this.props.id || this.props.name}_${index}`,
                header: record.data[headerField] || "",
                samples: (record.data[sampleField] || "")
                    .split(SAMPLE_SEPARATOR)
                    .filter((sample) => sample.trim())
                    .slice(0, MAX_SAMPLES),
                value,
                options,
                required: Boolean(target && target.required),
                duplicate: Boolean(value) && (usage.get(value) || []).length > 1,
                unknown,
            };
        });
    }

    async onTargetChange(column, ev) {
        const select = ev.target;
        const value = select.value || false;
        const others = (value && this.usage.get(value)) || [];
        if (this.props.readonly || others.some((record) => record !== column.record)) {
            // Duplicate guard: a target feeds one column only.
            select.value = column.value;
            return;
        }
        await column.record.update({ [this.props.targetField]: value });
    }
}

export const mappingGridField = {
    component: MappingGridField,
    displayName: _t("Column mapping grid"),
    supportedTypes: ["one2many"],
    supportedOptions: [
        { label: _t("Header field"), name: "header_field", type: "field" },
        { label: _t("Sample field"), name: "sample_field", type: "field" },
        { label: _t("Target field"), name: "target_field", type: "field" },
        { label: _t("Mapping specification field"), name: "spec_field", type: "field" },
    ],
    useSubView: true,
    isEmpty: () => false,
    fieldDependencies: ({ options }) => [
        { name: options.spec_field || "mapping_spec", type: "json" },
    ],
    extractProps: ({ options }) => ({
        headerField: options.header_field,
        sampleField: options.sample_field,
        targetField: options.target_field,
        specField: options.spec_field,
    }),
};

registry.category("fields").add("verifiscale_mapping_grid", mappingGridField);
