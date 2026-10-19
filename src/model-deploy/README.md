# model-deploy

Serves trained models for online and batch inference (the course template's placeholder).
Nothing runs here yet: in MS2 every model is either local and small (the MiniLM embedding model,
inside the processor and the MCP server) or an API (DeepSeek, OpenAI or Gemini for language,
Jev for relevance).

Planned: if the relevance model of `model-training` beats Jev alone in the MS3 evaluation, it is
served here (Cloud Run or a Vertex AI endpoint), and the api-service's relevance step calls it.
