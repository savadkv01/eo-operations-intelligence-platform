{% macro start_build_lineage() %}
  {% if execute %}
    create table if not exists {{ adapter.quote(target.database) }}.{{ adapter.quote(target.schema) }}._build_lineage (
      invocation_id varchar, run_id varchar, command varchar,
      started_at timestamp, finished_at timestamp, status varchar,
      expected_models integer, successful_models integer
    );
    insert into {{ adapter.quote(target.database) }}.{{ adapter.quote(target.schema) }}._build_lineage
    values ('{{ invocation_id }}',
      nullif('{{ env_var("AIRFLOW_RUN_ID", "") | replace("'", "''") }}', ''),
      '{{ flags.WHICH | replace("'", "''") }}', current_timestamp, null, 'started', null, null);
  {% else %}
    select 1;
  {% endif %}
{% endmacro %}
