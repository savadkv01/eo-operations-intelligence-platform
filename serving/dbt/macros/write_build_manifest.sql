{% macro write_build_manifest() %}
  create table if not exists {{ adapter.quote(target.database) }}.{{ adapter.quote(target.schema) }}._build_manifest (
    run_id varchar,
    git_sha varchar,
    built_at timestamp,
    gold_snapshot_ts timestamp,
    model_count integer,
    test_pass integer,
    test_warn integer,
    test_error integer
  );

  insert into {{ adapter.quote(target.database) }}.{{ adapter.quote(target.schema) }}._build_manifest
  select
    nullif('{{ env_var("AIRFLOW_RUN_ID", "") | replace("'", "''") }}', ''),
    nullif('{{ env_var("GIT_SHA", "") | replace("'", "''") }}', ''),
    current_timestamp,
    null,
    {{ results | selectattr('node.resource_type', 'equalto', 'model')
               | selectattr('status', 'equalto', 'success') | list | length }},
    {{ results | selectattr('node.resource_type', 'equalto', 'test')
               | selectattr('status', 'equalto', 'pass') | list | length }},
    {{ results | selectattr('node.resource_type', 'equalto', 'test')
               | selectattr('status', 'equalto', 'warn') | list | length }},
    {{ results | selectattr('node.resource_type', 'equalto', 'test')
               | selectattr('status', 'in', ['error', 'fail']) | list | length }};

  {% if execute and flags.WHICH in ['run', 'build'] %}
    {% set expected = [] %}
    {% for node in graph.nodes.values() if node.resource_type == 'model'
        and node.package_name == project_name and node.config.enabled
        and node.config.materialized != 'ephemeral' %}
      {% do expected.append(node.unique_id) %}
    {% endfor %}
    {% set succeeded = [] %}
    {% for result in results if result.node.resource_type == 'model' and result.status == 'success' %}
      {% do succeeded.append(result.node.unique_id) %}
    {% endfor %}
    {% set expected_tests = [] %}
    {% set successful_tests = [] %}
    {% if flags.WHICH == 'build' %}
      {% for node in graph.nodes.values() if node.resource_type == 'test'
          and node.package_name == project_name and node.config.enabled %}
        {% do expected_tests.append(node.unique_id) %}
      {% endfor %}
      {% for result in results if result.node.resource_type == 'test'
          and result.status in ['pass', 'warn'] %}
        {% do successful_tests.append(result.node.unique_id) %}
      {% endfor %}
    {% endif %}
    {% set unsuccessful = results | rejectattr('status', 'in', ['success', 'pass', 'warn']) | list %}
    update {{ adapter.quote(target.database) }}.{{ adapter.quote(target.schema) }}._build_lineage
    set finished_at = current_timestamp,
        expected_models = {{ expected | length }},
        successful_models = {{ succeeded | length }},
        status = {% if expected | length > 0 and expected | sort == succeeded | sort
                       and expected_tests | sort == successful_tests | sort
                       and unsuccessful | length == 0 %}'complete'{% else %}'incomplete'{% endif %}
    where invocation_id = '{{ invocation_id }}' and status = 'started';
  {% elif execute %}
    update {{ adapter.quote(target.database) }}.{{ adapter.quote(target.schema) }}._build_lineage
    set finished_at = current_timestamp, status = 'non_build'
    where invocation_id = '{{ invocation_id }}' and status = 'started';
  {% endif %}
{% endmacro %}
