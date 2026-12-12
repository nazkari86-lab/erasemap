import com.sun.star.animations.TransitionSubType;
import com.sun.star.animations.TransitionType;
import com.sun.star.animations.XAnimate;
import com.sun.star.animations.XAnimateMotion;
import com.sun.star.animations.XAnimateSet;
import com.sun.star.animations.XAnimationNode;
import com.sun.star.animations.XAnimationNodeSupplier;
import com.sun.star.animations.XTransitionFilter;
import com.sun.star.beans.NamedValue;
import com.sun.star.beans.PropertyValue;
import com.sun.star.bridge.XUnoUrlResolver;
import com.sun.star.comp.helper.Bootstrap;
import com.sun.star.container.XEnumeration;
import com.sun.star.container.XEnumerationAccess;
import com.sun.star.container.XNamed;
import com.sun.star.drawing.XDrawPages;
import com.sun.star.drawing.XDrawPagesSupplier;
import com.sun.star.drawing.XShape;
import com.sun.star.frame.XComponentLoader;
import com.sun.star.lang.XComponent;
import com.sun.star.presentation.EffectNodeType;
import com.sun.star.presentation.ParagraphTarget;
import com.sun.star.uno.AnyConverter;
import com.sun.star.uno.UnoRuntime;
import com.sun.star.uno.XComponentContext;
import java.nio.file.Path;
import java.util.HashSet;
import java.util.Locale;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Confirms the native animation nodes imported by a running Impress instance. */
public final class VerifyAnimation {
    private static final int EXPECTED_SLIDES = 14;
    private static final double MAX_SECONDS = 3.0;
    private static final Pattern LINE_PATH = Pattern.compile(
        "\\s*M\\s+([-+0-9.]+)\\s+([-+0-9.]+)\\s+L\\s+([-+0-9.]+)\\s+([-+0-9.]+)\\s*"
    );

    private record TimedShape(String id, double at) {}

    private static final class Stats {
        final Set<String> targets = new HashSet<>();
        final Set<TimedShape> visible = new HashSet<>();
        final Set<TimedShape> filtered = new HashSet<>();
        int fades, wipes, moves, missing, roots, mainSequences, automaticStarts, manualStarts;
        double end;

        int appearances() {
            return (int) visible.stream().filter(shape -> !filtered.contains(shape)).count();
        }
    }

    private static <T> T as(Class<T> type, Object object) {
        return UnoRuntime.queryInterface(type, object);
    }

    private static PropertyValue property(String name, Object value) {
        PropertyValue result = new PropertyValue();
        result.Name = name;
        result.Value = value;
        return result;
    }

    private static void require(boolean condition, String message) {
        if (!condition) throw new AssertionError(message);
    }

    private static void visit(Object object, double base, Stats stats) throws Exception {
        XAnimationNode node = as(XAnimationNode.class, object);
        require(node != null, "Impress returned an unrecognized animation node");
        Object begin = node.getBegin();
        double start = base;
        if (begin instanceof Number delay) {
            require(Double.isFinite(delay.doubleValue()) && delay.doubleValue() >= 0,
                    "Invalid imported start delay");
            start += delay.doubleValue();
        } else if (!AnyConverter.isVoid(begin)) {
            stats.manualStarts++;
        }

        for (NamedValue item : node.getUserData()) {
            if (!item.Name.equals("node-type") || !(item.Value instanceof Number value)) continue;
            switch (value.shortValue()) {
                case EffectNodeType.TIMING_ROOT -> stats.roots++;
                case EffectNodeType.MAIN_SEQUENCE -> stats.mainSequences++;
                case EffectNodeType.AFTER_PREVIOUS -> {
                    require(start == 0, "The automatic group does not start at page show");
                    stats.automaticStarts++;
                }
                case EffectNodeType.ON_CLICK, EffectNodeType.INTERACTIVE_SEQUENCE -> stats.manualStarts++;
                default -> { }
            }
        }

        XAnimate animation = as(XAnimate.class, object);
        if (animation != null) inspectEffect(node, animation, start, stats);

        XEnumerationAccess children = as(XEnumerationAccess.class, object);
        if (children != null) {
            XEnumeration enumeration = children.createEnumeration();
            while (enumeration.hasMoreElements()) visit(enumeration.nextElement(), start, stats);
        }
    }

    private static void inspectEffect(XAnimationNode node, XAnimate animation, double at, Stats stats) {
        Object raw = animation.getTarget();
        XShape shape = raw instanceof ParagraphTarget p ? p.Shape : as(XShape.class, raw);
        if (shape == null) {
            stats.missing++;
            return;
        }
        String id = UnoRuntime.generateOid(shape);
        stats.targets.add(id);
        TimedShape target = new TimedShape(id, at);
        Object duration = node.getDuration();
        require(duration instanceof Number, "An effect has no numeric duration");
        double seconds = ((Number) duration).doubleValue();
        require(Double.isFinite(seconds) && seconds > 0, "An effect has an invalid duration");
        stats.end = Math.max(stats.end, at + seconds);

        XAnimateSet set = as(XAnimateSet.class, animation);
        if (set != null) {
            require("Visibility".equals(set.getAttributeName()) && Boolean.TRUE.equals(set.getTo()),
                    "Expected the visibility set for an entrance");
            stats.visible.add(target);
            return;
        }
        XTransitionFilter filter = as(XTransitionFilter.class, animation);
        if (filter != null) {
            require(filter.getMode() && seconds > .001, "Expected a continuous entrance filter");
            if (filter.getTransition() == TransitionType.FADE
                    && filter.getSubtype() == TransitionSubType.CROSSFADE) {
                stats.fades++;
            } else {
                require(filter.getTransition() == TransitionType.BARWIPE
                        && filter.getSubtype() == TransitionSubType.LEFTTORIGHT && filter.getDirection(),
                        "Expected a left-to-right wipe");
                stats.wipes++;
            }
            stats.filtered.add(target);
            return;
        }
        XAnimateMotion motion = as(XAnimateMotion.class, animation);
        require(motion != null && seconds > .001, "Expected a continuous motion path");
        Matcher path = LINE_PATH.matcher(String.valueOf(motion.getPath()));
        require(path.matches(), "Missing or malformed imported motion path: " + motion.getPath());
        double x = Double.parseDouble(path.group(1));
        double y = Double.parseDouble(path.group(2));
        require((x != 0 || y != 0)
                && Double.parseDouble(path.group(3)) == 0 && Double.parseDouble(path.group(4)) == 0,
                "Expected motion from an offset to the drawn position");
        stats.moves++;
    }

    private static void verify(Path deck, int port) throws Exception {
        XComponentContext local = Bootstrap.createInitialComponentContext(null);
        XUnoUrlResolver resolver = as(XUnoUrlResolver.class,
            local.getServiceManager().createInstanceWithContext("com.sun.star.bridge.UnoUrlResolver", local));
        XComponentContext remote = as(XComponentContext.class, resolver.resolve(
            "uno:socket,host=127.0.0.1,port=" + port + ";urp;StarOffice.ComponentContext"));
        XComponentLoader loader = as(XComponentLoader.class,
            remote.getServiceManager().createInstanceWithContext("com.sun.star.frame.Desktop", remote));
        XComponent document = loader.loadComponentFromURL(deck.toAbsolutePath().toUri().toString(),
            "_blank", 0, new PropertyValue[] { property("Hidden", true), property("ReadOnly", true) });
        require(document != null, "Impress did not open " + deck);
        try {
            XDrawPages pages = as(XDrawPagesSupplier.class, document).getDrawPages();
            require(pages.getCount() == EXPECTED_SLIDES, "Expected " + EXPECTED_SLIDES + " slides");
            int fades = 0, wipes = 0, moves = 0, appearances = 0;
            for (int i = 0; i < pages.getCount(); i++) {
                Object page = pages.getByIndex(i);
                XAnimationNodeSupplier supplier = as(XAnimationNodeSupplier.class, page);
                require(supplier != null, "Slide " + (i + 1) + " has no animation supplier");
                Stats stats = new Stats();
                visit(supplier.getAnimationNode(), 0, stats);
                System.out.printf(Locale.ROOT,
                    "%02d %s | fades=%d wipes=%d moves=%d appearances=%d shapes=%d missing=%d auto=%d manual=%d end=%.3fs%n",
                    i + 1, as(XNamed.class, page).getName(), stats.fades, stats.wipes, stats.moves,
                    stats.appearances(), stats.targets.size(), stats.missing, stats.automaticStarts,
                    stats.manualStarts, stats.end);
                require(stats.missing == 0 && stats.filtered.stream().allMatch(stats.visible::contains),
                        "Slide " + (i + 1) + " has an unresolved target or incomplete entrance");
                require(stats.roots == 1 && stats.mainSequences == 1
                        && stats.automaticStarts == 1 && stats.manualStarts == 0,
                        "Slide " + (i + 1) + " lacks a single automatic sequence");
                require(stats.fades + stats.wipes + stats.moves > 0 && stats.end <= MAX_SECONDS + .00001,
                        "Slide " + (i + 1) + " needs a continuous effect and a cue window up to 3s");
                fades += stats.fades;
                wipes += stats.wipes;
                moves += stats.moves;
                appearances += stats.appearances();
            }
            require(fades > 0 && wipes > 0 && moves > 0 && appearances > 0,
                    "The deck needs at least one instance of each effect");
            System.out.printf("Total | fades=%d wipes=%d moves=%d appearances=%d missing=0%n",
                    fades, wipes, moves, appearances);
        } finally {
            document.dispose();
        }
    }

    public static void main(String[] args) {
        if (args.length != 2) {
            System.err.println("Usage: VerifyAnimation /path/to/presentation.odp UNO_PORT");
            System.exit(2);
        }
        try {
            verify(Path.of(args[0]), Integer.parseInt(args[1]));
        } catch (Exception | AssertionError error) {
            error.printStackTrace(System.err);
            System.exit(1);
        }
        System.exit(0);
    }
}
