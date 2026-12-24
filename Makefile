.PHONY: doctor tools static up fence break down shift policy-change check-state passkey-check test pack verify tamper report recorded inbox demo workshop handover-demo test-demo
.DEFAULT_GOAL := doctor

doctor:
	@python3 recipe/doctor.py

# Download only on explicit request or as part of up. Static and test never fetch.
tools:
	@recipe/tools.sh

static:
	@.tools/openshell-v0.1.12/openshell policy lint policy/base.yaml
	@python3 -m fence policy
	@python3 -m fence metrics-policy

# The Gateway, profile and listeners are shared across runs.
up break down fence:
	@mkdir -p .tools/run
	@flock --close --nonblock --conflict-exit-code 75 .tools/run/stack.lock \
	  $(if $(filter fence,$@),python3 -m fence run,recipe/$@.sh) || { rc=$$?; \
	  [ $$rc != 75 ] || echo "Another command is using the live stack. Nothing was started or changed." >&2; exit $$rc; }

# Only an explicit command-line selection may opt into a paid model.
# The Python entry point holds the same stack lock for the entire shift.
shift policy-change:
	@python3 -m shift $(if $(filter policy-change,$@),--review-metrics,) $(if $(filter command line,$(origin SHIFT_MODEL)),--model "$$SHIFT_MODEL",)

passkey-check:
	@python3 recipe/passkey.py

# Explicit local readback for the human. Never part of offline evidence review.
check-state:
	@python3 -B -m shift.status

# These targets never start an agent, gateway, live probes or the live control.
pack:
	@python3 -m pack pack

verify tamper report:
	@python3 -m pack $@ $(if $(filter command line,$(origin PACK)),--pack="$$PACK",)

# The committed live run of 22 December. Every verdict is recomputed, none is read back.
recorded: tools
	@python3 -B -m examples.recorded

inbox:
	@python3 -m pack inbox

handover-demo: tools
	@python3 -B -m tests.inbox_demo

demo: tools
	@$(MAKE) --no-print-directory static >/dev/null
	@echo "OK · OpenShell prover · both policies match their reviewed limits, checked in both directions"
	@python3 -m pack demo

# Prepared tools only. The human reviews disposable mock actions in a terminal.
workshop:
	@python3 -B -m tests.workshop

# Prepared tools only. All four shifts and their latest pointer are disposable.
test-demo:
	@python3 -B -m tests.demo

test:
	@for file in recipe/*.sh; do bash -n "$$file" || exit 1; done
	@python3 -m compileall -q fence recipe mock pack shift tests
	@python3 -m tests.strict
