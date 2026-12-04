from rest_framework import serializers

# Columns that are always filled by the server from the authenticated user's scope.
SERVER_MANAGED = ("tenant_id", "inst_id", "created_by", "created_at", "updated_by", "updated_at")


class ColumnNameModelSerializer(serializers.ModelSerializer):
    """ModelSerializer that mirrors real database column names.

    * A ForeignKey `customer` (db_column customer_id) is read/written as `customer_id`.
    * tenant_id / inst_id / created_* / updated_* are read-only; views inject them.
    * References to rows of another tenant (or, for branch users, another branch) are rejected.
    """

    def get_fields(self):
        fields = super().get_fields()
        for f in self.Meta.model._meta.concrete_fields:
            if f.is_relation and f.name in fields:
                field = fields.pop(f.name)
                if f.attname not in fields:  # an explicitly declared <col>_id field wins
                    field.source = f.name
                    fields[f.attname] = field
        writable_scope = getattr(self.Meta, "writable_scope_fields", ())
        for name in SERVER_MANAGED:
            if name in fields and name not in writable_scope and not fields[name].read_only:
                # Reads the raw column attribute (e.g. instance.inst_id), never the related object.
                fields[name] = serializers.ReadOnlyField()
        return fields

    def _scope(self):
        request = self.context.get("request")
        user = getattr(request, "user", None)
        tenant = self.context.get("tenant_id")
        if tenant is None and self.instance is not None and not isinstance(self.instance, (list, tuple)):
            tenant = getattr(self.instance, "tenant_id", None)
        if tenant is None and user is not None:
            tenant = user.tenant_id
        return user, tenant

    def validate(self, attrs):
        attrs = super().validate(attrs)
        user, tenant = self._scope()
        if user is None:
            return attrs
        for key, value in attrs.items():
            if not hasattr(value, "_meta"):
                continue
            ref_tenant = getattr(value, "tenant_id", None)
            if tenant and ref_tenant and int(ref_tenant) != int(tenant):
                raise serializers.ValidationError({key: "Referenced record belongs to another tenant."})
            ref_inst = getattr(value, "inst_id", None)
            if (user.branch_id and ref_inst and value._meta.model_name != "institution"
                    and int(ref_inst) != user.branch_id):
                raise serializers.ValidationError({key: "Referenced record belongs to another branch."})
        return attrs
