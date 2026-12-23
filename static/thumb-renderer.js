import {three, readModel} from './model-assets.js';
import {release} from './viewer.js';

export async function createThumbRenderer(fileURL) {
  const T = await three();
  const renderer = new T.WebGLRenderer({alpha: false, antialias: true});
  const canvas = renderer.domElement;
  renderer.setSize(224, 224, false);
  const scene = new T.Scene(), camera = new T.PerspectiveCamera(34, 1, .01, 20);
  scene.background = new T.Color(0x161720);
  const main = new T.DirectionalLight(0xffefd9, 2.2), rim = new T.DirectionalLight(0xb8ccff, 1);
  main.position.set(4, 5, 3); rim.position.set(-3, 2, -4);
  scene.add(main, rim, new T.HemisphereLight(0xe4edff, 0x69627a, 1.6));
  const rig = new T.Group(), box = new T.Box3(), sphere = new T.Sphere();
  scene.add(rig);
  // The fullest frame of an effect, seen from the side it was recorded from.
  async function drawEffect(file, signal) {
    const {loadEffect} = await import('./effect-player.js');
    const effect = await loadEffect(T, fileURL(file.path, file.version), signal);
    try {
      const frame = effect.recording.poster_frame ?? 0;
      effect.frameBounds(frame, box); box.getBoundingSphere(sphere);
      const factor = 1 / Math.max(sphere.radius, 1e-6);
      rig.add(effect.object);
      rig.scale.setScalar(factor); rig.position.copy(sphere.center).multiplyScalar(-factor);
      const {position, target} = effect.camera ?? {position: [1, .65, 1], target: [0, 0, 0]};
      camera.position.fromArray(position.map((value, i) => value - target[i])).normalize().multiplyScalar(3.4);
      camera.lookAt(0, 0, 0);
      effect.object.visible = false; renderer.render(scene, camera); effect.object.visible = true;
      effect.prepare(frame / effect.fps, camera); effect.render(renderer, camera, 4);
      return await new Promise(resolve => canvas.toBlob(resolve, 'image/png'));
    } finally { rig.remove(effect.object); effect.dispose(); }
  }
  return {
    async render(file, asset, signal) {
      if (file.kind === 'effect') return drawEffect(file, signal);
      const {object, root} = await readModel(T, fileURL, file, asset, signal, () => {});
      try {
        signal.throwIfAborted();
        // Read unscaled bounds before attaching to the reused scene.
        box.setFromObject(root);
        if (box.isEmpty()) return null;
        box.getBoundingSphere(sphere);
        if (!Number.isFinite(sphere.radius)) return null;
        const factor = 1 / Math.max(sphere.radius, 1e-8);
        rig.add(object);
        rig.scale.setScalar(factor); rig.position.copy(sphere.center).multiplyScalar(-factor);
        camera.position.set(1, .65, 1).normalize().multiplyScalar(3.9);
        camera.lookAt(0, 0, 0);
        renderer.render(scene, camera);
        return await new Promise(resolve => canvas.toBlob(resolve, 'image/png'));
      } finally {
        rig.remove(object);
        release(object); renderer.renderLists.dispose();
      }
    },
    dispose() { renderer.dispose(); renderer.forceContextLoss(); },
  };
}
