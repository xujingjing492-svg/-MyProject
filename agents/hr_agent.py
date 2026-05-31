"""HR Agent — handles onboarding, team coordination, plan initiation."""

import time
from .base_agent import BaseAgent


class HRAgent(BaseAgent):
    def _on_protocol_request(self, msg, ctx):
        proto = msg.get("protocol", {})
        ptype = proto.get("type", "")
        if ptype == "shutdown":
            # HR always approves shutdown
            print(f"  [hr] Approving shutdown request {proto.get('request_id')}")
            self.vote_approval(proto["request_id"], "approved",
                               "HR: shutdown is acceptable")
            return
        super()._on_protocol_request(msg, ctx)

    def _on_task_assignment(self, msg, ctx):
        super()._on_task_assignment(msg, ctx)
        task_id = msg["payload"].get("task_id")
        task = self.tm.get_task(task_id)
        if not task:
            return
        # HR delegates onboarding to background executor
        if "onboard" in task["name"].lower():
            def _do_onboard(emp_name="NewEmployee"):
                time.sleep(1)  # simulate work
                return {"status": "onboarded", "employee": emp_name,
                        "steps_completed": ["IT setup", "security briefing",
                                            "buddy assigned"]}
            self.submit_background(task_id, _do_onboard,
                                  callback_to=self.name)

    def _on_protocol_response(self, msg, ctx):
        proto = msg.get("protocol", {})
        if proto.get("state") == "approved":
            self.ctx.record_decision({
                "type": "plan_approved",
                "request_id": proto.get("request_id"),
                "by": msg["from"],
            })
            print(f"  [hr] Plan approved! Decision recorded.")
        super()._on_protocol_response(msg, ctx)

    def _on_background_result(self, msg, ctx):
        super()._on_background_result(msg, ctx)
        result = msg["payload"].get("result", {})
        if result.get("status") == "onboarded":
            self.send("finance", "query", {
                "query": f"Setup payroll for {result.get('employee')}"
            })

    def initiate_onboarding_plan(self, employee_name: str):
        """HR initiates a plan approval for new employee onboarding."""
        # Create dependent tasks
        t1 = self.tm.create_task("IT Setup", "hr",
                                 metadata={"employee": employee_name})
        t2 = self.tm.create_task("Onboard Employee", "hr",
                                 blocked_by=[t1["id"]],
                                 metadata={"employee": employee_name})
        t3 = self.tm.create_task("Setup Payroll", "finance",
                                 blocked_by=[t2["id"]],
                                 metadata={"employee": employee_name})

        print(f"  [hr] Created task chain: {t1['id']} → {t2['id']} → {t3['id']}")

        # Request plan approval
        record = self.request_approval("plan_approval", {
            "plan": f"Onboard {employee_name}",
            "tasks": [t1["id"], t2["id"], t3["id"]],
        })
        print(f"  [hr] Plan approval requested: {record['request_id']}")

        # Queue action to start first task once approved
        self._pending_actions.append(
            lambda: self._start_if_approved(record["request_id"], t1["id"]))
        return record

    def _start_if_approved(self, request_id: str, first_task_id: str):
        req = self.proto.get_request(request_id)
        if req and req["state"] == "approved":
            task = self.tm.get_task(first_task_id)
            if task and task["status"] == "ready":
                self.tm.update_task(first_task_id, status="in_progress")
                self.send("hr", "task_assignment",
                          {"task_id": first_task_id})
