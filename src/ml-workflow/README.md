# ml-workflow

Orchestrates the end-to-end pipeline with Vertex AI Pipelines (the course template's
placeholder). Nothing runs here yet: in MS2 the pipeline is orchestrated by Docker Compose
(`make run`: collector, then processor, then the services).

Planned for MS3: the same containers as pipeline components (collect, process, build the gold
sets, train the relevance model, evaluate), each reading and writing versioned data in GCS, so
a new corpus or a retrained model goes through the same steps and checks in the cloud.
