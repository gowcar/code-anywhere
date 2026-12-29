#import <Foundation/Foundation.h>
#import <CoreGraphics/CoreGraphics.h>

// CoreGraphics exposes these Objective-C classes at runtime but does not publish
// headers for them. Keep this program small so a macOS update can be checked in
// isolation before the browser profile or VNC server is touched.
@class CGVirtualDisplay;

@interface CGVirtualDisplayDescriptor : NSObject
@property(retain, nonatomic) dispatch_queue_t queue;
@property(nonatomic) unsigned int vendorID;
@property(nonatomic) unsigned int productID;
@property(nonatomic) unsigned int serialNum;
@property(copy, nonatomic) NSString *name;
@property(nonatomic) CGSize sizeInMillimeters;
@property(nonatomic) unsigned int maxPixelsWide;
@property(nonatomic) unsigned int maxPixelsHigh;
@property(nonatomic) CGPoint redPrimary;
@property(nonatomic) CGPoint greenPrimary;
@property(nonatomic) CGPoint bluePrimary;
@property(nonatomic) CGPoint whitePoint;
@property(copy, nonatomic) void (^terminationHandler)(id, CGVirtualDisplay *);
@end

@interface CGVirtualDisplayMode : NSObject
- (instancetype)initWithWidth:(unsigned int)width height:(unsigned int)height refreshRate:(double)rate;
@end

@interface CGVirtualDisplaySettings : NSObject
@property(retain, nonatomic) NSArray *modes;
@property(nonatomic) unsigned int hiDPI;
@property(nonatomic) unsigned int rotation;
@end

@interface CGVirtualDisplay : NSObject
- (instancetype)initWithDescriptor:(CGVirtualDisplayDescriptor *)descriptor;
- (BOOL)applySettings:(CGVirtualDisplaySettings *)settings;
@property(readonly, nonatomic) unsigned int displayID;
@end

static CGVirtualDisplay *activeDisplay;

static void fail(const char *message) {
    fprintf(stderr, "mac-browser-display: %s\n", message);
    fflush(stderr);
    exit(1);
}

static void createDisplay(unsigned int width, unsigned int height) {
    @autoreleasepool {
        Class descriptorClass = NSClassFromString(@"CGVirtualDisplayDescriptor");
        Class displayClass = NSClassFromString(@"CGVirtualDisplay");
        Class modeClass = NSClassFromString(@"CGVirtualDisplayMode");
        Class settingsClass = NSClassFromString(@"CGVirtualDisplaySettings");
        if (!descriptorClass || !displayClass || !modeClass || !settingsClass)
            fail("virtual display API is unavailable");

        CGVirtualDisplayDescriptor *descriptor = [descriptorClass new];
        descriptor.queue = dispatch_get_main_queue();
        descriptor.name = @"Code Anywhere Browser";
        descriptor.vendorID = 0x4341;
        descriptor.productID = 0x4252;
        descriptor.serialNum = arc4random();
        descriptor.sizeInMillimeters = CGSizeMake(300, 190);
        descriptor.maxPixelsWide = width;
        descriptor.maxPixelsHigh = height;
        descriptor.redPrimary = CGPointMake(0.640, 0.330);
        descriptor.greenPrimary = CGPointMake(0.300, 0.600);
        descriptor.bluePrimary = CGPointMake(0.150, 0.060);
        descriptor.whitePoint = CGPointMake(0.3127, 0.3290);
        descriptor.terminationHandler = ^(id ignored, CGVirtualDisplay *ended) {
            fprintf(stderr, "mac-browser-display: display terminated\n");
            fflush(stderr);
            exit(1);
        };

        activeDisplay = [[displayClass alloc] initWithDescriptor:descriptor];
        if (!activeDisplay) fail("could not create virtual display");
        CGVirtualDisplayMode *mode = [[modeClass alloc] initWithWidth:width height:height refreshRate:60];
        CGVirtualDisplaySettings *settings = [settingsClass new];
        settings.modes = @[mode];
        settings.hiDPI = 0;
        settings.rotation = 0;
        if (![activeDisplay applySettings:settings]) fail("could not apply display mode");

        BOOL arranged = NO;
        for (int attempt = 0; attempt < 80; ++attempt) {
            usleep(100000);
            CGDirectDisplayID id = activeDisplay.displayID;
            if (!id) continue;
            if (!arranged) {
                CGRect mainBounds = CGDisplayBounds(CGMainDisplayID());
                CGDisplayConfigRef config;
                if (CGBeginDisplayConfiguration(&config) == kCGErrorSuccess) {
                    CGConfigureDisplayMirrorOfDisplay(config, id, kCGNullDirectDisplay);
                    CGConfigureDisplayOrigin(config, id,
                                             (int)CGRectGetMaxX(mainBounds),
                                             (int)CGRectGetMinY(mainBounds));
                    CGCompleteDisplayConfiguration(config, kCGConfigureForSession);
                    arranged = YES;
                }
            }
            if (attempt % 10 == 0 &&
                (CGDisplayPixelsWide(id) != width || CGDisplayPixelsHigh(id) != height)) {
                CFArrayRef modes = CGDisplayCopyAllDisplayModes(id, NULL);
                if (modes) {
                    for (CFIndex index = 0; index < CFArrayGetCount(modes); ++index) {
                        CGDisplayModeRef candidate = (CGDisplayModeRef)CFArrayGetValueAtIndex(modes, index);
                        if (CGDisplayModeGetPixelWidth(candidate) != width ||
                            CGDisplayModeGetPixelHeight(candidate) != height) continue;
                        CGDisplayConfigRef config;
                        if (CGBeginDisplayConfiguration(&config) == kCGErrorSuccess) {
                            CGConfigureDisplayWithDisplayMode(config, id, candidate, NULL);
                            CGCompleteDisplayConfiguration(config, kCGConfigureForSession);
                        }
                        break;
                    }
                    CFRelease(modes);
                }
            }
            if (CGDisplayPixelsWide(id) != width || CGDisplayPixelsHigh(id) != height)
                continue;
            CGRect bounds = CGDisplayBounds(id);
            if (id == CGMainDisplayID() ||
                CGRectIntersectsRect(bounds, CGDisplayBounds(CGMainDisplayID())))
                fail("virtual display overlaps the main display");
            printf("{\"display_id\":%u,\"left\":%.0f,\"top\":%.0f,\"width\":%u,\"height\":%u}\n",
                   id, bounds.origin.x, bounds.origin.y, width, height);
            fflush(stdout);
            return;
        }
        fail("display did not reach the requested size");
    }
}

int main(int argc, char **argv) {
    if (argc != 3) fail("usage: mac-browser-display WIDTH HEIGHT");
    int width = atoi(argv[1]);
    int height = atoi(argv[2]);
    if (width < 640 || width > 3840 || height < 480 || height > 2160)
        fail("screen dimensions are outside supported bounds");
    @autoreleasepool {
        dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
            createDisplay((unsigned int)width, (unsigned int)height);
        });
        dispatch_main();
    }
}
