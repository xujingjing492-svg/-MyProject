"""Finance Agent — budgets, expenses, financial approvals."""

import time
from .base_agent import BaseAgent


class FinanceAgent(BaseAgent):
    def _on_protocol_request(self, msg, ctx):
        proto = msg.get("protocol", {})
        ptype = proto.get("type", "")
        request_id = proto.get("request_id", "")

        if ptype == "plan_approval":
            payload = msg.get("payload", {})
            # Finance checks budget impact
            plan = payload.get("plan", "")
            if "onboard" in plan.lower():
                print(f"  [finance] Onboarding budget approved — APPROVING {request_id}")
                self.vote_approval(request_id, "approved",
                                   "Finance: onboarding budget allocated")
            else:
                # Default approve with note
                print(f"  [finance] Reviewing plan — APPROVING {request_id}")
                self.vote_approval(request_id, "approved",
                                   "Finance: no budget concerns")
            return

        if ptype == "shutdown":
            print(f"  [finance] Approving shutdown request {request_id}")
            self.vote_approval(request_id, "approved",
                               "Finance: accounts reconciled, shutdown OK")
            return

        super()._on_protocol_request(msg, ctx)

    def _on_query(self, msg, ctx):
        query = msg["payload"].get("query", "")
        policy_api = self.tools.get("policy")

        if "expense" in query.lower() and policy_api:
            result = policy_api.query("expense")
            response = self.llm.chat(self.name, f"query: {query}", ctx)
            self.send(msg["from"], "query_response", {
                "query": query, "response": response,
                "policy_data": result,
            })
        elif "payroll" in query.lower():
            def _setup_payroll():
                time.sleep(1.2)
                return {"status": "payroll_active", "account": "EMP-001"}
            self.send(msg["from"], "query_response", {
                "query": query,
                "response": "Payroll setup initiated in background.",
            })
            # Create a background task for payroll
            task = self.tm.create_task("Setup Payroll Account", "finance",
                                       metadata={"query": query})
            self.submit_background(task["id"], _setup_payroll,
                                  callback_to=self.name)
        else:
            response = self.llm.chat(self.name, f"query: {query}", ctx)
            self.send(msg["from"], "query_response", {
                "query": query, "response": response,
            })

    def _on_task_assignment(self, msg, ctx):
        super()._on_task_assignment(msg, ctx)
        task_id = msg["payload"].get("task_id")
        task = self.tm.get_task(task_id)
        if task and "payroll" in task["name"].lower():
            def _do_payroll():
                time.sleep(1.0)
                return {"status": "payroll_active", "account": "EMP-001"}
            self.submit_background(task_id, _do_payroll,
                                  callback_to=self.name)
