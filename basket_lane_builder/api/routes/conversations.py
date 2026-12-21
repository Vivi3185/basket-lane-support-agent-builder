"""Tenant- and customer-scoped conversation endpoints."""

from __future__ import annotations

from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, status

from ...conversation_models import ConversationReply
from ...models import CustomerIdentity
from ...security.request_context import TrustedRequestContext
from ..dependencies import get_services, get_trusted_request_context, is_valid_context
from ..schemas import (
    ConversationMessageRequest,
    ConversationReplyResponse,
    ConversationStatusResponse,
    StartConversationRequest,
)

router = APIRouter(prefix="/api/v1/conversations", tags=["conversations"])


def _scope_id(tenant_id: str, conversation_id: UUID) -> str:
    """Namespace the Stage 5 session key without changing its existing contract."""

    return f"api-v1:{tenant_id}:{conversation_id.hex}"


def _owned_state(services, conversation_id: UUID, context: TrustedRequestContext):
    scoped_id = _scope_id(context.tenant_id, conversation_id)
    state = services.state_store.load(scoped_id, context.customer_subject)
    if (
        state is None
        or state.session_id != scoped_id
        or state.customer_subject != context.customer_subject
    ):
        # Missing and foreign conversations intentionally share one response.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="conversation not found")
    return state


def _reply(conversation_id: UUID, reply: ConversationReply) -> ConversationReplyResponse:
    return ConversationReplyResponse(
        conversation_id=str(conversation_id),
        reply=reply.text,
        intent=reply.intent.value,
        version=reply.state.version,
        confirmation_pending=reply.state.confirmation_pending,
        handed_off=reply.handed_off,
    )


@router.post("", response_model=ConversationReplyResponse, status_code=status.HTTP_201_CREATED)
def start_conversation(
    body: StartConversationRequest,
    context: TrustedRequestContext = Depends(get_trusted_request_context),
    services=Depends(get_services),
) -> ConversationReplyResponse:
    if not is_valid_context(context):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="authentication required")
    conversation_id = uuid4()
    scoped_id = _scope_id(context.tenant_id, conversation_id)
    reply = services.controller.handle_turn(
        scoped_id,
        CustomerIdentity(context.customer_subject),
        body.message,
    )
    return _reply(conversation_id, reply)


@router.post("/{conversation_id}/messages", response_model=ConversationReplyResponse)
def continue_conversation(
    conversation_id: UUID,
    body: ConversationMessageRequest,
    context: TrustedRequestContext = Depends(get_trusted_request_context),
    services=Depends(get_services),
) -> ConversationReplyResponse:
    if not is_valid_context(context):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="authentication required")
    # Preflight prevents a random path ID from creating a new Stage 5 state.
    _owned_state(services, conversation_id, context)
    reply = services.controller.handle_turn(
        _scope_id(context.tenant_id, conversation_id),
        CustomerIdentity(context.customer_subject),
        body.message,
    )
    return _reply(conversation_id, reply)


@router.get("/{conversation_id}", response_model=ConversationStatusResponse)
def get_conversation(
    conversation_id: UUID,
    context: TrustedRequestContext = Depends(get_trusted_request_context),
    services=Depends(get_services),
) -> ConversationStatusResponse:
    if not is_valid_context(context):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="authentication required")
    state = _owned_state(services, conversation_id, context)
    return ConversationStatusResponse(
        conversation_id=str(conversation_id),
        status="awaiting_confirmation" if state.confirmation_pending else "active",
        intent=state.active_intent.value,
        version=state.version,
    )
