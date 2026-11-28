import unittest

from edge_vision.domain import Frame, utc_now
from edge_vision.inference import (
    BoundingBox,
    Detection,
    FeatureDefinition,
    ModelBinding,
    ModelDescriptor,
    ModelRegistry,
    MultiModelInferenceScheduler,
    PolygonRoi,
    SharedInferenceScheduler,
    filter_by_rois,
)


class FakeModel:
    def __init__(
        self,
        version="1",
        task="object-detection",
        model_id="person-object",
        labels=("person", "car"),
        device="cpu",
    ):
        self._descriptor = ModelDescriptor(
            model_id, version, "fake", task, 640, 640, "v1", labels, device
        )
        self.calls = 0

    @property
    def descriptor(self):
        return self._descriptor

    def infer(self, frame):
        self.calls += 1
        return [Detection("person", 0.9, BoundingBox(0.1, 0.1, 0.3, 0.3))]

    def close(self):
        pass


class CountingPipeline:
    def __init__(self, pipeline_id):
        self.pipeline_id = pipeline_id

    def evaluate(self, frame, shared_detections):
        return len(shared_detections)


class MultiModelPipeline:
    def __init__(self, feature_id, bindings):
        self.definition = FeatureDefinition(feature_id, tuple(bindings))

    def evaluate(self, frame, model_outputs):
        return {role: len(detections) for role, detections in model_outputs.items()}


class InferenceTests(unittest.TestCase):
    def test_shared_detector_runs_once_for_three_pipelines(self):
        model = FakeModel()
        registry = ModelRegistry()
        registry.register(model)
        registry.activate("person-object", "1")
        scheduler = SharedInferenceScheduler(registry, "person-object")
        result = scheduler.process(
            Frame("cam", 1, utc_now(), b"pixels"),
            [CountingPipeline("ppe"), CountingPipeline("fall"), CountingPipeline("object")],
        )
        self.assertEqual(model.calls, 1)
        self.assertEqual(result, {"ppe": 1, "fall": 1, "object": 1})

    def test_model_activation_compatibility_and_rollback(self):
        registry = ModelRegistry()
        registry.register(FakeModel("1"))
        registry.register(FakeModel("2"))
        registry.register(FakeModel("3", task="pose"))
        registry.activate("person-object", "1")
        registry.activate("person-object", "2")
        with self.assertRaises(ValueError):
            registry.activate("person-object", "3")
        self.assertEqual(registry.rollback("person-object"), "1")

    def test_feature_can_use_multiple_models_and_share_models_with_other_features(self):
        person = FakeModel(model_id="person-object", labels=("person", "forklift", "car"))
        ppe = FakeModel(model_id="ppe", task="ppe-detection", labels=("helmet", "shoes"))
        site_objects = FakeModel(
            model_id="site-objects", labels=("crane", "excavator", "container")
        )
        registry = ModelRegistry()
        for model in (person, ppe, site_objects):
            registry.register(model)
            registry.activate(model.descriptor.model_id, "1")

        ppe_pipeline = MultiModelPipeline(
            "ppe",
            (
                ModelBinding("person_detector", "person-object", required_labels=("person",)),
                ModelBinding("ppe_detector", "ppe", accepted_tasks=("ppe-detection",)),
            ),
        )
        object_pipeline = MultiModelPipeline(
            "object",
            (
                ModelBinding("base_objects", "person-object"),
                ModelBinding("site_objects", "site-objects", required_labels=("excavator",)),
            ),
        )

        result = MultiModelInferenceScheduler(registry).process(
            Frame("cam", 1, utc_now(), b"pixels"),
            [ppe_pipeline, object_pipeline],
        )

        self.assertEqual(
            result,
            {
                "ppe": {"person_detector": 1, "ppe_detector": 1},
                "object": {"base_objects": 1, "site_objects": 1},
            },
        )
        self.assertEqual(person.calls, 1)
        self.assertEqual(ppe.calls, 1)
        self.assertEqual(site_objects.calls, 1)

    def test_binding_rejects_incompatible_model_task_or_labels(self):
        registry = ModelRegistry()
        model = FakeModel(model_id="objects", labels=("person",))
        registry.register(model)
        registry.activate("objects", "1")

        with self.assertRaises(ValueError):
            registry.validate_binding(
                ModelBinding("objects", "objects", required_labels=("forklift",))
            )
        with self.assertRaises(ValueError):
            registry.validate_binding(ModelBinding("pose", "objects", accepted_tasks=("pose",)))

    def test_gpu_model_is_rejected_for_cpu_edge_product(self):
        with self.assertRaises(ValueError):
            FakeModel(device="gpu")

    def test_roi_include_and_exclude(self):
        inside = Detection("person", 0.9, BoundingBox(0.1, 0.1, 0.3, 0.3))
        outside = Detection("person", 0.9, BoundingBox(0.7, 0.7, 0.9, 0.9))
        include = PolygonRoi("work", ((0, 0), (0.5, 0), (0.5, 0.5), (0, 0.5)))
        small_exclusion = PolygonRoi("hole", ((0.15, 0.15), (0.25, 0.15), (0.2, 0.25)), True)
        self.assertEqual(filter_by_rois([inside, outside], [include]), [inside])
        self.assertEqual(filter_by_rois([inside, outside], [include, small_exclusion]), [])


if __name__ == "__main__":
    unittest.main()
