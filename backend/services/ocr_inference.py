"""Bridge upstream infer(custom_streamer=...) and stock DeepSeek-OCR infer().

Caller must serialize access to the model while generate is temporarily wrapped.
No model source files or downloaded checkpoints are modified.
"""
import inspect
import time


def infer_with_streamer(
    model,
    tokenizer,
    streamer=None,
    stop_flag=None,
    max_new_tokens=None,
    timeout_seconds=None,
    **kwargs,
):
    needs_wrap = (
        streamer is not None
        or stop_flag is not None
        or max_new_tokens is not None
        or timeout_seconds is not None
    )
    if not needs_wrap:
        return model.infer(tokenizer, **kwargs)
    if (
        'custom_streamer' in inspect.signature(model.infer).parameters
        and stop_flag is None
        and max_new_tokens is None
        and timeout_seconds is None
    ):
        return model.infer(tokenizer, custom_streamer=streamer, **kwargs)
    generate = model.generate
    had_override = 'generate' in model.__dict__
    previous = model.__dict__.get('generate')
    deadline = (time.monotonic() + float(timeout_seconds)) if timeout_seconds else None

    def streamed_generate(*args, **generation_kwargs):
        if streamer is not None:
            generation_kwargs['streamer'] = streamer
        if max_new_tokens is not None:
            cur_max = generation_kwargs.get('max_new_tokens')
            generation_kwargs['max_new_tokens'] = (
                min(int(cur_max), int(max_new_tokens)) if cur_max is not None else int(max_new_tokens)
            )
        extra_criteria = []
        if stop_flag is not None or deadline is not None:
            from transformers import StoppingCriteria, StoppingCriteriaList
            if stop_flag is not None:
                class StopRequested(StoppingCriteria):
                    def __call__(self, input_ids, scores, **unused):
                        return bool(stop_flag.get('stop'))
                extra_criteria.append(StopRequested())
            if deadline is not None:
                class TimeLimitExceeded(StoppingCriteria):
                    def __call__(self, input_ids, scores, **unused):
                        return time.monotonic() >= deadline
                extra_criteria.append(TimeLimitExceeded())
            criteria = list(generation_kwargs.get('stopping_criteria') or [])
            generation_kwargs['stopping_criteria'] = StoppingCriteriaList(criteria + extra_criteria)
        return generate(*args, **generation_kwargs)

    model.generate = streamed_generate
    try:
        return model.infer(tokenizer, **kwargs)
    finally:
        if had_override:
            model.generate = previous
        else:
            del model.generate
