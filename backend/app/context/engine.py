from backend.app.core.schemas import IntentEvent


class ContextEngine:
    def build(self, event: IntentEvent, application="web_browser", task=None):
        return {
            "protocol_version": "1.0",
            "intent": event.intent.value,
            "confidence": event.confidence,
            "context": {
                "current_application": application,
                "session": event.session_id,
                "task": task,
                "input_field_buffer": task or "mock_query_placeholder",
            },
        }
